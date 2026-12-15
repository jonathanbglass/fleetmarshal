import React, { useState } from 'react';
import { Authenticator, View, Image, useTheme } from '@aws-amplify/ui-react';
import '@aws-amplify/ui-react/styles.css';
import { useNavigate, useLocation } from 'react-router-dom';

const API_URL = import.meta.env.VITE_API_URL || '';
const COGNITO_DOMAIN = import.meta.env.VITE_COGNITO_DOMAIN || 'fleetmarshal-dev.auth.us-east-1.amazoncognito.com';
const CLIENT_ID = import.meta.env.VITE_USER_POOL_CLIENT_ID || '';

export default function Login() {
    const navigate = useNavigate();
    const location = useLocation();
    const [ssoMode, setSsoMode] = useState(false);
    const [ssoEmail, setSsoEmail] = useState('');
    const [ssoLoading, setSsoLoading] = useState(false);
    const [ssoError, setSsoError] = useState(null);

    const getRedirectPath = () => {
        // First check React Router state (works for email/password login)
        const from = location.state?.from;
        if (from?.pathname) {
            return from.pathname + (from.search || '');
        }
        // Fallback: check sessionStorage for pending invite (works after Google OAuth redirect)
        const pendingToken = sessionStorage.getItem('pendingInviteToken');
        if (pendingToken) {
            sessionStorage.removeItem('pendingInviteToken');
            return `/accept-invite?token=${pendingToken}`;
        }
        return '/dashboard';
    };

    const handleSsoSubmit = async (e) => {
        e.preventDefault();
        if (!ssoEmail.trim() || !ssoEmail.includes('@')) {
            setSsoError('Please enter a valid email address');
            return;
        }
        setSsoLoading(true);
        setSsoError(null);

        try {
            const resp = await fetch(`${API_URL}/saml/resolve-idp?email=${encodeURIComponent(ssoEmail.trim())}`);
            const data = await resp.json();

            if (data.ssoEnabled && data.idpName) {
                // Redirect to Cognito Hosted UI with the specific IdP
                const redirectUri = encodeURIComponent(window.location.origin + '/');
                const ssoUrl = `https://${COGNITO_DOMAIN}/oauth2/authorize?identity_provider=${encodeURIComponent(data.idpName)}&redirect_uri=${redirectUri}&response_type=code&client_id=${CLIENT_ID}&scope=openid+email+profile`;
                window.location.href = ssoUrl;
            } else {
                setSsoError(`SSO is not configured for @${ssoEmail.split('@')[1]}. Contact your admin or sign in with email/password.`);
            }
        } catch (err) {
            setSsoError('Failed to check SSO configuration. Please try again.');
        } finally {
            setSsoLoading(false);
        }
    };

    return (
        <div className="flex justify-center items-center h-screen bg-gray-50">
            <div className="w-full max-w-md">
                {!ssoMode ? (
                    <>
                        <Authenticator socialProviders={['google']}>
                            {({ signOut, user }) => {
                                if (user) {
                                    navigate(getRedirectPath(), { replace: true });
                                    return <div>Redirecting...</div>;
                                }
                                return (
                                    <main>
                                        <h1>Hello {user.username}</h1>
                                        <button onClick={signOut}>Sign out</button>
                                    </main>
                                )
                            }}
                        </Authenticator>

                        {/* SSO Button */}
                        <div className="mt-4 text-center">
                            <div className="relative my-3">
                                <div className="absolute inset-0 flex items-center">
                                    <div className="w-full border-t border-gray-200" />
                                </div>
                                <div className="relative flex justify-center text-sm">
                                    <span className="bg-gray-50 px-4 text-gray-400">or</span>
                                </div>
                            </div>
                            <button
                                onClick={() => setSsoMode(true)}
                                className="w-full py-2.5 px-4 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 bg-white hover:bg-gray-50 transition-colors flex items-center justify-center gap-2"
                            >
                                <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                                    <path strokeLinecap="round" strokeLinejoin="round" d="M15 7a2 2 0 012 2m4 0a6 6 0 01-7.743 5.743L11 17H9v2H7v2H4a1 1 0 01-1-1v-2.586a1 1 0 01.293-.707l5.964-5.964A6 6 0 1121 9z" />
                                </svg>
                                Sign in with SSO
                            </button>
                        </div>
                    </>
                ) : (
                    /* SSO Email Input */
                    <div className="bg-white shadow-md rounded-xl p-8 border border-gray-100">
                        <button
                            onClick={() => { setSsoMode(false); setSsoError(null); }}
                            className="text-sm text-indigo-600 hover:text-indigo-800 mb-4"
                        >
                            ← Back to sign in
                        </button>
                        <h2 className="text-xl font-bold text-gray-900 mb-2">Sign in with SSO</h2>
                        <p className="text-sm text-gray-500 mb-6">Enter your work email and we'll redirect you to your company's identity provider.</p>

                        {ssoError && (
                            <div className="bg-red-50 border-l-4 border-red-400 p-3 mb-4 rounded-r-md">
                                <p className="text-sm text-red-700">{ssoError}</p>
                            </div>
                        )}

                        <form onSubmit={handleSsoSubmit} className="space-y-4">
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Work Email</label>
                                <input
                                    type="email"
                                    value={ssoEmail}
                                    onChange={e => { setSsoEmail(e.target.value); setSsoError(null); }}
                                    placeholder="you@company.com"
                                    autoFocus
                                    className="w-full border border-gray-300 rounded-lg px-4 py-2.5 text-sm focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 outline-none"
                                />
                            </div>
                            <button
                                type="submit"
                                disabled={ssoLoading}
                                className="w-full py-2.5 bg-indigo-600 hover:bg-indigo-700 text-white font-medium rounded-lg text-sm transition-colors disabled:opacity-50"
                            >
                                {ssoLoading ? 'Checking...' : 'Continue with SSO →'}
                            </button>
                        </form>
                    </div>
                )}
            </div>
        </div>
    );
}
