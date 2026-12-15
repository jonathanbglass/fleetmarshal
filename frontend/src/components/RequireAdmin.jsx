import React from 'react';
import { Navigate } from 'react-router-dom';

/**
 * Gate Admin-only routes until /profile has loaded.
 *
 * Without this wait, profile === null on hard reload makes
 * `profile?.role === 'Admin'` false and redirects to /dashboard
 * (e.g. reload on /org-structure).
 */
export default function RequireAdmin({ profile, children }) {
    if (profile == null) {
        return (
            <div className="p-8 text-center text-gray-500 text-sm" role="status">
                Loading...
            </div>
        );
    }
    if (profile.role !== 'Admin') {
        return <Navigate to="/dashboard" replace />;
    }
    return children;
}
