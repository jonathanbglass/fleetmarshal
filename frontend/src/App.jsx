import React, { createContext, useContext, useEffect, useState } from 'react';
import { BrowserRouter as Router, Routes, Route, Link, Navigate, useNavigate, useLocation } from 'react-router-dom';
import { Amplify } from 'aws-amplify';
import { Hub } from 'aws-amplify/utils';
import { Authenticator, useAuthenticator } from '@aws-amplify/ui-react';
import '@aws-amplify/ui-react/styles.css';

import Connections from './pages/Connections';
import Dashboard from './pages/Dashboard';
import Details from './pages/Details';
import IamSetup from './pages/IamSetup';
import Landing from './pages/Landing';
import Settings from './pages/Settings';
import Login from './pages/Login';
import SignUp from './pages/SignUp';
import UserManagement from './pages/UserManagement';
import InviteUsers from './pages/InviteUsers';
import AcceptInvite from './pages/AcceptInvite';
import AdminSettings from './pages/AdminSettings';
import AuditLog from './pages/AuditLog';
import Billing from './pages/Billing';
import Onboarding from './pages/Onboarding';
import SamlSettings from './pages/SamlSettings';
import Migrate from './pages/Migrate';
import OrgStructure from './pages/OrgStructure';
import TerraformRepos from './pages/TerraformRepos';
import PrivacyPolicy from './pages/PrivacyPolicy';
import SelfHost from './pages/SelfHost';
import CookieConsent from './components/CookieConsent';
import RequireAdmin from './components/RequireAdmin';
import AppSidebar from './components/AppSidebar';
import { client } from './api/client';
import { clearCache, setTenantId } from './api/queryCache';
import { reportAuthSession } from './api/authSession';
import './App.css'

// Profile context for tier-aware components
export const ProfileContext = createContext(null);

// Configure Amplify
Amplify.configure({
  Auth: {
    Cognito: {
      userPoolId: import.meta.env.VITE_USER_POOL_ID,
      userPoolClientId: import.meta.env.VITE_USER_POOL_CLIENT_ID,
      loginWith: {
        oauth: {
          domain: import.meta.env.VITE_COGNITO_DOMAIN || 'fleetmarshal-dev.auth.us-east-1.amazoncognito.com',
          scopes: ['openid', 'email', 'profile'],
          redirectSignIn: [window.location.origin + '/'],
          redirectSignOut: [window.location.origin + '/'],
          responseType: 'code',
        }
      }
    }
  }
});

function RequireAuth({ children }) {
  const { authStatus } = useAuthenticator((context) => [context.authStatus]);
  const location = useLocation();

  if (authStatus === 'configuring') {
    return <div>Loading...</div>;
  }

  if (authStatus !== 'authenticated') {
    return <Login />;
  }
  return children;
}


function App() {
  return (
    <Authenticator.Provider>
      <Router>
        <AppRoutes />
        <CookieConsent />
      </Router>
    </Authenticator.Provider>
  );
}

function AppRoutes() {
  const { user, signOut, authStatus } = useAuthenticator((context) => [context.user, context.authStatus]);
  const navigate = useNavigate();
  const [profile, setProfile] = useState(null);
  const [profileError, setProfileError] = useState(false);

  useEffect(() => {
    if (authStatus === 'authenticated') {
      client.get('/profile')
        .then(data => {
          setProfile(data);
          setProfileError(false);
          if (data?.tenantId) setTenantId(data.tenantId);
        })
        .catch(err => {
          console.error('Failed to load profile', err);
          setProfileError(true);
        });
    }
  }, [authStatus]);

  // Audit login when Cognito reports a fresh signed-in session (not page refresh).
  useEffect(() => {
    return Hub.listen('auth', ({ payload }) => {
      if (payload.event === 'signedIn') {
        reportAuthSession('login', { source: 'web' });
      }
    });
  }, []);

  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const handleSignOut = async () => {
    // Must audit while the ID token is still valid.
    await reportAuthSession('logout', { source: 'web' });
    clearCache();
    await signOut();
    navigate('/');
  };

  function ProtectedLayout() {
    // User is authenticated but has no profile (e.g. federated sign-in without accepted invite)
    if (profileError) {
      const retryProfile = () => {
        client.get('/profile', { fresh: true })
          .then(data => {
            setProfile(data);
            setProfileError(false);
            if (data?.tenantId) setTenantId(data.tenantId);
          })
          .catch(() => { });
      };
      return (
        <div className="min-h-screen bg-gray-50 flex items-center justify-center p-4">
          <div className="bg-white shadow-lg rounded-lg p-8 max-w-md w-full text-center">
            <div className="text-5xl mb-4">📬</div>
            <h1 className="text-xl font-bold text-gray-900 mb-2">Invitation Pending</h1>
            <p className="text-gray-500 mb-6">
              It looks like you haven't accepted your invitation yet. Please check your email for the invite link and click it to join your team.
            </p>
            <div className="flex gap-3 justify-center">
              <button
                onClick={retryProfile}
                className="px-6 py-2 bg-gray-200 text-gray-700 rounded-md hover:bg-gray-300 font-medium text-sm"
              >
                Try Again
              </button>
              <button
                onClick={handleSignOut}
                className="px-6 py-2 bg-indigo-600 text-white rounded-md hover:bg-indigo-700 font-medium text-sm"
              >
                Sign Out
              </button>
            </div>
          </div>
        </div>
      );
    }

    return (
      <div className="min-h-screen bg-gray-50 text-gray-900">
        <ProfileContext.Provider value={profile}>
          <AppSidebar
            profile={profile}
            user={user}
            onSignOut={handleSignOut}
            mobileOpen={mobileNavOpen}
            onNavigate={() => setMobileNavOpen(false)}
          />

          {/* Mobile top bar (hamburger) — desktop uses the left rail */}
          <div className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-gray-200 bg-white px-4 md:hidden">
            <button
              type="button"
              aria-label="Open navigation"
              onClick={() => setMobileNavOpen(true)}
              className="rounded-md p-2 text-gray-600 hover:bg-gray-100"
            >
              <svg className="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
                <path strokeLinecap="round" strokeLinejoin="round" d="M4 6h16M4 12h16M4 18h16" />
              </svg>
            </button>
            <Link to="/dashboard" className="font-bold text-lg text-indigo-600">FleetMarshal</Link>
          </div>

          <div className="md:pl-60 flex min-h-screen flex-col">
            <main className="flex-1">
              <Routes>
                <Route path="/dashboard" element={<Dashboard />} />
                <Route path="/connections" element={<Connections />} />
                <Route path="/terraform-repos" element={<TerraformRepos />} />
                <Route path="/migrate" element={<RequireAdmin profile={profile}><Migrate /></RequireAdmin>} />
                <Route path="/org-structure" element={<RequireAdmin profile={profile}><OrgStructure /></RequireAdmin>} />
                <Route path="/settings" element={<Settings />} />
                <Route path="/details/:id" element={<Details />} />
                <Route path="/docs" element={<UserManagement />} />
                <Route path="/invite-users" element={<RequireAdmin profile={profile}><InviteUsers /></RequireAdmin>} />
                <Route path="/admin" element={<RequireAdmin profile={profile}><AdminSettings /></RequireAdmin>} />
                <Route path="/audit-log" element={<RequireAdmin profile={profile}><AuditLog /></RequireAdmin>} />
                <Route path="/billing" element={<RequireAdmin profile={profile}><Billing /></RequireAdmin>} />
                <Route path="/onboarding" element={<Onboarding />} />
                <Route path="/admin/saml" element={<RequireAdmin profile={profile}><SamlSettings /></RequireAdmin>} />
              </Routes>
            </main>

            <footer style={{ background: '#1f2937', color: '#9ca3af', padding: '16px 0', textAlign: 'center', fontSize: '13px' }}>
              <div style={{ maxWidth: '1200px', margin: '0 auto', display: 'flex', justifyContent: 'center', alignItems: 'center', gap: '16px', flexWrap: 'wrap' }}>
                <span>© 2026 Jonathan Glass</span>
                <span style={{ color: '#4b5563' }}>·</span>
                <Link to="/privacy" style={{ color: '#9ca3af', textDecoration: 'none' }}>Privacy Policy</Link>
                <span style={{ color: '#4b5563' }}>·</span>
                <button
                  onClick={() => window.__openCookiePreferences && window.__openCookiePreferences()}
                  style={{ color: '#9ca3af', textDecoration: 'none', background: 'none', border: 'none', cursor: 'pointer', fontSize: '13px', padding: 0 }}
                >
                  Cookie Preferences
                </button>
              </div>
            </footer>
          </div>
        </ProfileContext.Provider>
      </div>
    );
  }

  return (
    <Routes>
      <Route path="/" element={authStatus === 'authenticated'
        ? (() => { const t = sessionStorage.getItem('pendingInviteToken'); if (t) { sessionStorage.removeItem('pendingInviteToken'); return <Navigate to={`/accept-invite?token=${t}`} replace />; } return <Navigate to="/dashboard" replace />; })()
        : <Landing />} />
      <Route path="/iam-setup" element={<IamSetup />} />
      <Route path="/self-host" element={<SelfHost />} />
      <Route path="/privacy" element={<PrivacyPolicy />} />
      <Route path="/login" element={<Login />} />
      <Route path="/signup" element={<SignUp />} />
      <Route path="/accept-invite" element={<AcceptInvite />} />
      <Route path="/*" element={
        <RequireAuth>
          <ProtectedLayout />
        </RequireAuth>
      } />
    </Routes>
  )
}

export default App;
