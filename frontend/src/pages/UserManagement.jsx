import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

const TOC_ITEMS = [
  { id: 'overview',              label: 'Overview' },
  { id: 'inviting-users',        label: 'Inviting Users' },
  { id: 'inv-self-service',      label: 'Self-Service Invitation',        indent: true },
  { id: 'inv-accepted',          label: 'When an Invite is Accepted',     indent: true },
  { id: 'managing-roles',        label: 'Managing Roles' },
  { id: 'roles-available',       label: 'Available Roles',               indent: true },
  { id: 'org-settings',          label: 'Organization Settings' },
  { id: 'first-time-setup',      label: 'First-Time Setup' },
  { id: 'troubleshooting',       label: 'Troubleshooting' },
];

function TableOfContents({ activeId }) {
  return (
    <aside style={{
      position: 'sticky',
      top: '5.5rem',
      alignSelf: 'flex-start',
      width: '220px',
      flexShrink: 0,
    }}>
      <div style={{
        background: '#fff',
        border: '1px solid #e5e7eb',
        borderRadius: '10px',
        padding: '18px 0 14px',
        boxShadow: '0 1px 4px rgba(0,0,0,0.06)',
      }}>
        <p style={{
          fontSize: '11px',
          fontWeight: 700,
          letterSpacing: '0.08em',
          textTransform: 'uppercase',
          color: '#9ca3af',
          padding: '0 18px 10px',
          borderBottom: '1px solid #f3f4f6',
          marginBottom: '8px',
        }}>
          On this page
        </p>
        <nav>
          {TOC_ITEMS.map(({ id, label, indent }) => {
            const isActive = activeId === id;
            return (
              <a
                key={id}
                href={`#${id}`}
                onClick={e => {
                  e.preventDefault();
                  document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
                }}
                style={{
                  display: 'block',
                  padding: indent ? '5px 18px 5px 30px' : '5px 18px',
                  fontSize: '13px',
                  fontWeight: isActive ? 600 : 400,
                  color: isActive ? '#4f46e5' : indent ? '#6b7280' : '#374151',
                  textDecoration: 'none',
                  borderLeft: isActive ? '2px solid #4f46e5' : '2px solid transparent',
                  marginLeft: isActive ? '0' : '0',
                  background: isActive ? '#eef2ff' : 'transparent',
                  transition: 'all 0.15s ease',
                  lineHeight: '1.4',
                }}
                onMouseEnter={e => { if (!isActive) { e.currentTarget.style.color = '#4f46e5'; e.currentTarget.style.background = '#f5f3ff'; } }}
                onMouseLeave={e => { if (!isActive) { e.currentTarget.style.color = indent ? '#6b7280' : '#374151'; e.currentTarget.style.background = 'transparent'; } }}
              >
                {label}
              </a>
            );
          })}
        </nav>
      </div>
    </aside>
  );
}

const UserManagement = () => {
  const [activeId, setActiveId] = useState('overview');
  const observerRef = useRef(null);

  useEffect(() => {
    const sectionIds = TOC_ITEMS.map(t => t.id);
    const elements = sectionIds.map(id => document.getElementById(id)).filter(Boolean);

    observerRef.current = new IntersectionObserver(
      entries => {
        // Find the topmost intersecting section
        const visible = entries
          .filter(e => e.isIntersecting)
          .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        if (visible.length > 0) {
          setActiveId(visible[0].target.id);
        }
      },
      { rootMargin: '-80px 0px -60% 0px', threshold: 0 }
    );

    elements.forEach(el => observerRef.current.observe(el));
    return () => observerRef.current?.disconnect();
  }, []);

  return (
    <div style={{ maxWidth: '1100px', margin: '0 auto', padding: '32px 24px', display: 'flex', gap: '40px', alignItems: 'flex-start' }}>

      {/* ── Left TOC ── */}
      <div className="docs-toc-sidebar">
        <TableOfContents activeId={activeId} />
      </div>

      {/* ── Main content ── */}
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ marginBottom: '24px' }}>
          <Link to="/dashboard" className="text-indigo-600 hover:text-indigo-800 mb-4 inline-block">&larr; Back to Dashboard</Link>
          <h1 className="text-3xl font-bold text-gray-900">Documentation</h1>
        </div>

        <div className="bg-white shadow sm:rounded-lg p-8 prose prose-indigo max-w-none">

          {/* Overview */}
          <section id="overview" className="mb-8">
            <h2 className="text-2xl font-bold text-gray-800 mb-4">Overview</h2>
            <p className="text-gray-600 mb-4">
              FleetMarshal uses a multi-tenant architecture with role-based access control:
            </p>
            <ul className="list-disc pl-5 space-y-2 text-gray-600">
              <li><strong>Authentication</strong>: Handled by <strong>AWS Cognito</strong> (Google OAuth or email/password).</li>
              <li><strong>Authorization &amp; Profile</strong>: Handled by <strong>DynamoDB</strong> (<code>UsersTable</code>). Links users to a <code>tenantId</code> and a <code>role</code>.</li>
              <li><strong>Tenant Isolation</strong>: Each organization has its own tenant. Users only see data belonging to their tenant.</li>
            </ul>
          </section>

          <hr className="my-8 border-gray-200" />

          {/* Inviting Users */}
          <section id="inviting-users" className="mb-8">
            <h2 className="text-2xl font-bold text-gray-800 mb-4">Inviting Users</h2>

            <div id="inv-self-service" className="mb-6">
              <h3 className="text-lg font-semibold text-gray-700 mb-2">Self-Service Invitation (Recommended)</h3>
              <p className="text-gray-600 mb-2">
                Admins can invite team members directly from the <Link to="/invite-users" className="text-indigo-600 hover:text-indigo-800 font-medium">Invite Users</Link> page.
              </p>
              <ol className="list-decimal pl-5 space-y-2 text-gray-600">
                <li>Navigate to <strong>Invite Users</strong> in the navigation bar.</li>
                <li>Enter the team member's email address.</li>
                <li>Select their role: <strong>Admin</strong>, <strong>Viewer</strong>, or <strong>ReadOnly</strong> (can be changed later).</li>
                <li>Click <strong>Send Invite</strong>.</li>
                <li>The invitee receives a branded email with an acceptance link.</li>
                <li>When they sign up or sign in, they are automatically added to your organization.</li>
              </ol>
              <div className="bg-blue-50 border-l-4 border-blue-400 p-4 mt-4">
                <h4 className="font-bold text-blue-800">SES Sandbox Note</h4>
                <p className="text-blue-700 text-sm">
                  While in SES sandbox mode, emails can only be delivered to verified email addresses.
                  The invite link is also shown on-screen after sending so you can share it manually.
                  Request SES production access via the AWS Console when ready for external users.
                </p>
              </div>
            </div>

            <div id="inv-accepted">
              <h3 className="text-lg font-semibold text-gray-700 mb-2">What Happens When an Invite is Accepted</h3>
              <ul className="list-disc pl-5 space-y-2 text-gray-600">
                <li>If the invitee already has a FleetMarshal account, they can accept from the link directly.</li>
                <li>If they don't have an account, they sign up via Google or email — the system auto-detects the pending invitation and links them to your organization.</li>
                <li>Invitations expire after <strong>7 days</strong> and can be revoked from the Invite Users page.</li>
              </ul>
            </div>
          </section>

          <hr className="my-8 border-gray-200" />

          {/* Managing Roles */}
          <section id="managing-roles" className="mb-8">
            <h2 className="text-2xl font-bold text-gray-800 mb-4">Managing Roles</h2>
            <p className="text-gray-600 mb-4">
              Roles can be managed from the <Link to="/admin" className="text-indigo-600 hover:text-indigo-800 font-medium">Admin</Link> panel. Admins can change any team member's role using the inline dropdown.
            </p>

            <div id="roles-available">
              <h3 className="text-lg font-semibold text-gray-700 mb-2">Available Roles</h3>
              <div className="space-y-3 mb-6">
                <div className="flex items-start gap-3">
                  <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-purple-100 text-purple-800 mt-0.5">Admin</span>
                  <p className="text-gray-600 text-sm">Full access. Create/delete connections, run scans, remediate issues, invite users, manage roles, rename organization.</p>
                </div>
                <div className="flex items-start gap-3">
                  <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-blue-100 text-blue-800 mt-0.5">Viewer</span>
                  <p className="text-gray-600 text-sm">View dashboard, details, and scan history. Cannot manage connections, run scans, or manage users.</p>
                </div>
                <div className="flex items-start gap-3">
                  <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-gray-100 text-gray-600 mt-0.5">ReadOnly</span>
                  <p className="text-gray-600 text-sm">Dashboard view only. Most restricted access level.</p>
                </div>
              </div>

              <div className="bg-yellow-50 border-l-4 border-yellow-400 p-4">
                <h4 className="font-bold text-yellow-800">Safety Guards</h4>
                <p className="text-yellow-700 text-sm">
                  Admins cannot change their own role or remove themselves from the organization. This prevents accidental lockouts.
                </p>
              </div>
            </div>
          </section>

          <hr className="my-8 border-gray-200" />

          {/* Organization Settings */}
          <section id="org-settings" className="mb-8">
            <h2 className="text-2xl font-bold text-gray-800 mb-4">Organization Settings</h2>
            <p className="text-gray-600 mb-4">
              From the <Link to="/admin" className="text-indigo-600 hover:text-indigo-800 font-medium">Admin</Link> panel, administrators can:
            </p>
            <ul className="list-disc pl-5 space-y-2 text-gray-600">
              <li><strong>Rename the organization</strong> — The business name appears in the navigation bar and on invitation emails.</li>
              <li><strong>View all team members</strong> — See who has access, their role, and when they joined.</li>
              <li><strong>Change user roles</strong> — Use the inline role dropdown next to each member.</li>
              <li><strong>Remove users</strong> — Immediately revokes access to the organization's data.</li>
            </ul>
          </section>

          <hr className="my-8 border-gray-200" />

          {/* First-Time Setup */}
          <section id="first-time-setup" className="mb-8">
            <h2 className="text-2xl font-bold text-gray-800 mb-4">First-Time Setup</h2>
            <ol className="list-decimal pl-5 space-y-2 text-gray-600">
              <li>Sign up via Google or email/password — a new organization is created automatically.</li>
              <li>Go to <Link to="/admin" className="text-indigo-600 hover:text-indigo-800 font-medium">Admin</Link> and rename your organization from "My Organization" to your company name.</li>
              <li>Navigate to <Link to="/connections" className="text-indigo-600 hover:text-indigo-800 font-medium">Connections</Link> to add your first AWS Organization.</li>
              <li>Use <Link to="/invite-users" className="text-indigo-600 hover:text-indigo-800 font-medium">Invite Users</Link> to bring in your team.</li>
            </ol>
          </section>

          <hr className="my-8 border-gray-200" />

          {/* Troubleshooting */}
          <section id="troubleshooting">
            <h2 className="text-2xl font-bold text-gray-800 mb-4">Troubleshooting</h2>
            <div className="space-y-4">
              <div className="bg-red-50 border-l-4 border-red-400 p-4">
                <h4 className="font-bold text-red-800">"User does not exist" upon Login</h4>
                <p className="text-red-700 text-sm">
                  Ensure the user is CONFIRMED in Cognito and exists in the <code>UsersTable</code>.
                </p>
              </div>
              <div className="bg-yellow-50 border-l-4 border-yellow-400 p-4">
                <h4 className="font-bold text-yellow-800">Invitation email not received</h4>
                <p className="text-yellow-700 text-sm">
                  SES is in sandbox mode — emails only deliver to verified addresses. Copy the invite link from the success message and share it directly.
                </p>
              </div>
              <div className="bg-yellow-50 border-l-4 border-yellow-400 p-4">
                <h4 className="font-bold text-yellow-800">"Admin" and "Invite Users" links not visible</h4>
                <p className="text-yellow-700 text-sm">
                  These links only appear for users with the <code>Admin</code> role. Check your role in the Admin panel, or ask an existing Admin to upgrade your role.
                </p>
              </div>
              <div className="bg-red-50 border-l-4 border-red-400 p-4">
                <h4 className="font-bold text-red-800">Redirected to landing page after login</h4>
                <p className="text-red-700 text-sm">
                  This has been fixed. Authenticated users visiting the root URL are now automatically redirected to the dashboard.
                </p>
              </div>
            </div>
          </section>

        </div>
      </div>

      {/* Responsive style: hide TOC on small screens */}
      <style>{`
        @media (max-width: 768px) {
          .docs-toc-sidebar { display: none; }
        }
      `}</style>
    </div>
  );
};

export default UserManagement;
