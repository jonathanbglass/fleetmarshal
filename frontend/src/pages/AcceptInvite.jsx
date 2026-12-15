import React, { useState, useEffect } from 'react';
import { useSearchParams, useNavigate } from 'react-router-dom';
import { useAuthenticator } from '@aws-amplify/ui-react';
import { client } from '../api/client';

const AcceptInvite = () => {
    const [searchParams] = useSearchParams();
    const navigate = useNavigate();
    const { authStatus } = useAuthenticator((context) => [context.authStatus]);
    const token = searchParams.get('token');

    const [status, setStatus] = useState('loading'); // loading | accepting | success | error | no-token
    const [result, setResult] = useState(null);
    const [error, setError] = useState(null);

    useEffect(() => {
        if (!token) {
            setStatus('no-token');
            return;
        }
        if (authStatus === 'authenticated') {
            acceptInvite();
        }
    }, [token, authStatus]);

    const acceptInvite = async () => {
        setStatus('accepting');
        try {
            const data = await client.post('/invitations/accept', { token });
            setResult(data);
            setStatus('success');
        } catch (err) {
            setError(err.message);
            setStatus('error');
        }
    };

    if (status === 'no-token') {
        return (
            <div className="min-h-screen bg-gray-50 flex items-center justify-center p-4">
                <div className="bg-white shadow-lg rounded-lg p-8 max-w-md w-full text-center">
                    <div className="text-4xl mb-4">⚠️</div>
                    <h1 className="text-xl font-bold text-gray-900 mb-2">Invalid Invitation Link</h1>
                    <p className="text-gray-500 mb-6">This invitation link is missing a token. Please check the link and try again.</p>
                    <button onClick={() => navigate('/')} className="px-6 py-2 bg-indigo-600 text-white rounded-md hover:bg-indigo-700 font-medium text-sm">
                        Go to Home
                    </button>
                </div>
            </div>
        );
    }

    if (authStatus !== 'authenticated') {
        const handleSignIn = () => {
            // Save the invite token so we can return here after OAuth redirect
            sessionStorage.setItem('pendingInviteToken', token);
            navigate('/login', { state: { from: { pathname: '/accept-invite', search: `?token=${token}` } } });
        };
        return (
            <div className="min-h-screen bg-gray-50 flex items-center justify-center p-4">
                <div className="bg-white shadow-lg rounded-lg p-8 max-w-md w-full text-center">
                    <div className="text-4xl mb-4">🔐</div>
                    <h1 className="text-xl font-bold text-gray-900 mb-2">Sign In Required</h1>
                    <p className="text-gray-500 mb-6">Please sign in or create an account to accept your invitation.</p>
                    <button onClick={handleSignIn} className="px-6 py-2 bg-indigo-600 text-white rounded-md hover:bg-indigo-700 font-medium text-sm">
                        Sign In
                    </button>
                </div>
            </div>
        );
    }

    if (status === 'loading' || status === 'accepting') {
        return (
            <div className="min-h-screen bg-gray-50 flex items-center justify-center p-4">
                <div className="bg-white shadow-lg rounded-lg p-8 max-w-md w-full text-center">
                    <div className="animate-spin text-4xl mb-4">⏳</div>
                    <h1 className="text-xl font-bold text-gray-900 mb-2">Accepting Invitation</h1>
                    <p className="text-gray-500">Please wait...</p>
                </div>
            </div>
        );
    }

    if (status === 'success') {
        return (
            <div className="min-h-screen bg-gray-50 flex items-center justify-center p-4">
                <div className="bg-white shadow-lg rounded-lg p-8 max-w-md w-full text-center">
                    <div className="text-4xl mb-4">🎉</div>
                    <h1 className="text-xl font-bold text-gray-900 mb-2">Welcome to {result?.businessName}!</h1>
                    <p className="text-gray-500 mb-2">
                        You've joined as <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-indigo-100 text-indigo-800">{result?.role}</span>
                    </p>
                    <p className="text-gray-400 text-sm mb-6">
                        You now have access to your team's AWS security dashboard.
                    </p>
                    <button onClick={() => { window.location.href = '/dashboard'; }} className="px-6 py-2 bg-indigo-600 text-white rounded-md hover:bg-indigo-700 font-medium text-sm">
                        Go to Dashboard
                    </button>
                </div>
            </div>
        );
    }

    // Error state
    return (
        <div className="min-h-screen bg-gray-50 flex items-center justify-center p-4">
            <div className="bg-white shadow-lg rounded-lg p-8 max-w-md w-full text-center">
                <div className="text-4xl mb-4">❌</div>
                <h1 className="text-xl font-bold text-gray-900 mb-2">Unable to Accept Invitation</h1>
                <p className="text-red-600 mb-6 text-sm">{error}</p>
                <button onClick={() => navigate('/')} className="px-6 py-2 bg-indigo-600 text-white rounded-md hover:bg-indigo-700 font-medium text-sm">
                    Go to Home
                </button>
            </div>
        </div>
    );
};

export default AcceptInvite;
