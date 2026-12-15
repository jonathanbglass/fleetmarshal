import React from 'react';
import { NavLink, Link } from 'react-router-dom';
import { isBillingEnabled } from '../billingFlag';

/**
 * Left navigation for authenticated layout.
 * Grouped IA: Overview → Organizations → Governance → Admin.
 */
export default function AppSidebar({
    profile,
    user,
    onSignOut,
    mobileOpen = false,
    onNavigate,
}) {
    const isAdmin = profile?.role === 'Admin';

    const linkClass = ({ isActive }) =>
        [
            'flex items-center rounded-md px-3 py-2 text-sm font-medium transition-colors',
            isActive
                ? 'bg-indigo-50 text-indigo-700'
                : 'text-gray-600 hover:bg-gray-100 hover:text-gray-900',
        ].join(' ');

    const sectionLabel = (label) => (
        <p className="px-3 pt-4 pb-1 text-xs font-semibold uppercase tracking-wider text-gray-400">
            {label}
        </p>
    );

    const go = () => {
        if (onNavigate) onNavigate();
    };

    const nav = (
        <div className="flex h-full flex-col">
            <div className="flex h-16 items-center border-b border-gray-200 px-4">
                <Link
                    to="/dashboard"
                    onClick={go}
                    className="text-xl font-bold text-indigo-600"
                >
                    FleetMarshal
                </Link>
            </div>

            <nav className="flex-1 overflow-y-auto px-2 py-2" aria-label="Main">
                {sectionLabel('Overview')}
                <NavLink to="/dashboard" className={linkClass} onClick={go}>
                    Dashboard
                </NavLink>
                <NavLink to="/docs" className={linkClass} onClick={go}>
                    Docs
                </NavLink>

                {sectionLabel('Organizations')}
                <NavLink to="/connections" className={linkClass} onClick={go}>
                    Connections
                </NavLink>
                <NavLink to="/terraform-repos" className={linkClass} onClick={go}>
                    Terraform
                </NavLink>
                {isAdmin && (
                    <NavLink to="/org-structure" className={linkClass} onClick={go}>
                        Org Structure
                    </NavLink>
                )}
                {isAdmin && (
                    <NavLink to="/migrate" className={linkClass} onClick={go}>
                        Migrate
                    </NavLink>
                )}

                {sectionLabel('Governance')}
                <NavLink to="/settings" className={linkClass} onClick={go}>
                    Approved Settings
                </NavLink>

                {isAdmin && (
                    <>
                        {sectionLabel('Admin')}
                        <NavLink to="/invite-users" className={linkClass} onClick={go}>
                            Invite Users
                        </NavLink>
                        <NavLink to="/admin" className={linkClass} onClick={go}>
                            Admin
                        </NavLink>
                        <NavLink to="/audit-log" className={linkClass} onClick={go}>
                            Audit Log
                        </NavLink>
                        <NavLink to="/self-host" className={linkClass} onClick={go}>
                            Install
                        </NavLink>
                        {isBillingEnabled() && (
                            <NavLink to="/billing" className={linkClass} onClick={go}>
                                Billing
                            </NavLink>
                        )}
                    </>
                )}
            </nav>

            <div className="border-t border-gray-200 p-4">
                {profile?.businessName && (
                    <p className="truncate text-sm font-medium text-gray-900">
                        {profile.businessName}
                        {profile?.tier === 'free_trial' && (
                            <span className="ml-2 inline-block rounded-full bg-amber-100 px-2 py-0.5 text-xs font-semibold text-amber-700">
                                Free Trial
                            </span>
                        )}
                    </p>
                )}
                <p className="mt-0.5 truncate text-xs text-gray-500">
                    {profile?.email || user?.username}
                </p>
                <button
                    type="button"
                    onClick={onSignOut}
                    className="mt-3 w-full rounded-md border border-gray-300 bg-gray-50 px-3 py-1.5 text-sm font-semibold text-gray-800 shadow-sm hover:bg-gray-100"
                >
                    Sign Out
                </button>
            </div>
        </div>
    );

    return (
        <>
            {/* Desktop rail */}
            <aside
                className="hidden md:fixed md:inset-y-0 md:flex md:w-60 md:flex-col md:border-r md:border-gray-200 md:bg-white"
                data-testid="app-sidebar-desktop"
            >
                {nav}
            </aside>

            {/* Mobile drawer */}
            {mobileOpen && (
                <div className="fixed inset-0 z-40 md:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
                    <button
                        type="button"
                        className="absolute inset-0 bg-black/40"
                        aria-label="Close navigation"
                        onClick={go}
                    />
                    <aside
                        className="absolute inset-y-0 left-0 w-64 bg-white shadow-xl"
                        data-testid="app-sidebar-mobile"
                    >
                        {nav}
                    </aside>
                </div>
            )}
        </>
    );
}
