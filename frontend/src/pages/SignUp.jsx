import React from 'react';
import { Authenticator } from '@aws-amplify/ui-react';
import '@aws-amplify/ui-react/styles.css';
import { useNavigate, Link } from 'react-router-dom';

export default function SignUp() {
    const navigate = useNavigate();

    return (
        <div className="min-h-screen bg-gradient-to-br from-indigo-50 via-white to-purple-50">
            {/* Header */}
            <nav className="bg-white/80 backdrop-blur shadow-sm">
                <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 flex justify-between h-16 items-center">
                    <Link to="/" className="font-bold text-xl text-indigo-600">FleetMarshal</Link>
                    <Link
                        to="/login"
                        className="text-sm font-medium text-gray-600 hover:text-indigo-600"
                    >
                        Already have an account? Sign in →
                    </Link>
                </div>
            </nav>

            {/* Hero + Sign-up form */}
            <div className="max-w-5xl mx-auto px-4 py-12 sm:py-16">
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-12 items-center">
                    {/* Left: Value prop */}
                    <div>
                        <h1 className="text-4xl font-extrabold text-gray-900 leading-tight mb-4">
                            Security visibility across every AWS Organization
                        </h1>
                        <p className="text-lg text-gray-600 mb-6">
                            Monitor security posture, track compliance, and get actionable insights — all in one dashboard.
                        </p>
                        <ul className="space-y-3 text-gray-700">
                            {[
                                'Real-time security scanning across all accounts',
                                'Compliance dashboard with security score',
                                'Remediate and revert when the connection allows writes',
                            ].map((item, i) => (
                                <li key={i} className="flex items-start gap-2">
                                    <span className="text-green-500 mt-0.5">✓</span>
                                    <span>{item}</span>
                                </li>
                            ))}
                        </ul>
                    </div>

                    {/* Right: Amplify sign-up */}
                    <div className="bg-white rounded-2xl shadow-xl p-6 sm:p-8 border border-gray-100">
                        <h2 className="text-xl font-bold text-gray-900 mb-1 text-center">Create your account</h2>
                        <p className="text-sm text-gray-500 mb-6 text-center">
                            Use the identity provider configured for this deployment.
                        </p>
                        <Authenticator
                            initialState="signUp"
                            socialProviders={['google']}
                            formFields={{
                                signUp: {
                                    email: {
                                        order: 1,
                                        placeholder: 'Work email address',
                                    },
                                    name: {
                                        order: 2,
                                        placeholder: 'Full name',
                                        label: 'Full Name',
                                        isRequired: true,
                                    },
                                    password: {
                                        order: 3,
                                        placeholder: 'Create a password',
                                    },
                                    confirm_password: {
                                        order: 4,
                                        placeholder: 'Confirm password',
                                    },
                                },
                            }}
                        >
                            {({ user }) => {
                                if (user) {
                                    navigate('/onboarding', { replace: true });
                                    return <div className="text-center text-gray-500">Redirecting to setup…</div>;
                                }
                                return null;
                            }}
                        </Authenticator>
                    </div>
                </div>
            </div>

            {/* Footer */}
            <footer className="text-center text-xs text-gray-400 py-6">
                © 2026 Jonathan Glass · <Link to="/privacy" className="hover:text-gray-600">Privacy Policy</Link>
            </footer>
        </div>
    );
}
