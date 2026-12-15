import React from 'react';
import { Link } from 'react-router-dom';

export default function PrivacyPolicy() {
    return (
        <div style={styles.wrapper}>
            <div style={styles.container}>
                <Link to="/" style={styles.backLink}>← Back to FleetMarshal</Link>

                <h1 style={styles.h1}>Privacy Policy</h1>
                <p style={styles.meta}>Last updated: February 15, 2026</p>

                <section style={styles.section}>
                    <h2 style={styles.h2}>1. Introduction</h2>
                    <p>
                        The operator of a FleetMarshal deployment is responsible for this policy.
                        Replace this page with your own before you invite other people. The text
                        below describes what this application does by default. Contact address
                        placeholder:{' '}
                        <a href="mailto:privacy@example.com" style={styles.link}>privacy@example.com</a>.
                    </p>
                </section>

                <section style={styles.section}>
                    <h2 style={styles.h2}>2. Information We Collect</h2>
                    <h3 style={styles.h3}>Account Information</h3>
                    <p>When you create an account, we collect:</p>
                    <ul style={styles.list}>
                        <li>Email address (for authentication and communication)</li>
                        <li>Organization name (entered during setup)</li>
                    </ul>

                    <h3 style={styles.h3}>Usage Data</h3>
                    <p>
                        We collect anonymized usage data to understand how the application is being used
                        and to improve the experience. This includes:
                    </p>
                    <ul style={styles.list}>
                        <li>Pages visited and features used</li>
                        <li>Browser type and device information</li>
                        <li>General geographic region (country level)</li>
                    </ul>

                    <h3 style={styles.h3}>What We Do NOT Collect</h3>
                    <ul style={styles.list}>
                        <li>AWS credentials — we use temporary STS sessions that expire automatically</li>
                        <li>Personal data from your AWS accounts</li>
                        <li>Financial or payment information</li>
                        <li>Sensitive personal identifiers</li>
                    </ul>
                </section>

                <section style={styles.section}>
                    <h2 style={styles.h2}>3. How We Use Your Information</h2>
                    <ul style={styles.list}>
                        <li>To provide and maintain the FleetMarshal service</li>
                        <li>To authenticate your identity and manage access</li>
                        <li>To understand how the application is used and identify areas for improvement</li>
                        <li>To send important service notifications (e.g., compliance alerts)</li>
                    </ul>
                </section>

                <section style={styles.section}>
                    <h2 style={styles.h2}>4. Cookies & Analytics</h2>
                    <p>
                        FleetMarshal uses Google Tag Manager for analytics purposes. These cookies help
                        us understand page views, feature usage, and general application performance.
                    </p>
                    <p>
                        <strong>Analytics cookies are only loaded after you provide consent</strong> through
                        our cookie banner. You can change your preference at any time by clicking
                        "Cookie Preferences" in the page footer.
                    </p>
                    <h3 style={styles.h3}>Essential Cookies</h3>
                    <p>
                        These cookies are required for the application to function and cannot be disabled.
                        They handle authentication sessions and security tokens through AWS Cognito.
                    </p>
                </section>

                <section style={styles.section}>
                    <h2 style={styles.h2}>5. Data Security</h2>
                    <p>
                        We take security seriously. Your data is protected through:
                    </p>
                    <ul style={styles.list}>
                        <li>Encryption in transit (TLS/HTTPS) and at rest (AES-256)</li>
                        <li>AWS Cognito for secure authentication</li>
                        <li>Role-based access control (RBAC) within the application</li>
                        <li>Tenant isolation — each organization's data is strictly separated</li>
                        <li>Temporary AWS STS credentials that expire automatically</li>
                    </ul>
                </section>

                <section style={styles.section}>
                    <h2 style={styles.h2}>6. Third-Party Services</h2>
                    <p>FleetMarshal integrates with the following third-party services:</p>
                    <ul style={styles.list}>
                        <li><strong>Amazon Web Services (AWS)</strong> — Cloud infrastructure and authentication (Cognito)</li>
                        <li><strong>Google Tag Manager</strong> — Analytics (opt-in only)</li>
                    </ul>
                    <p>Each third-party service operates under their own privacy policies.</p>
                </section>

                <section style={styles.section}>
                    <h2 style={styles.h2}>7. Data Retention</h2>
                    <p>
                        We retain your account data for as long as your account is active. Scan results
                        and audit logs are retained for 90 days. You may request deletion of your data
                        at any time by contacting us.
                    </p>
                </section>

                <section style={styles.section}>
                    <h2 style={styles.h2}>8. Your Rights</h2>
                    <p>You have the right to:</p>
                    <ul style={styles.list}>
                        <li>Access the personal data we hold about you</li>
                        <li>Request correction of inaccurate data</li>
                        <li>Request deletion of your data</li>
                        <li>Opt out of analytics tracking at any time</li>
                        <li>Export your data in a portable format</li>
                    </ul>
                </section>

                <section style={styles.section}>
                    <h2 style={styles.h2}>9. Changes to This Policy</h2>
                    <p>
                        We may update this Privacy Policy from time to time. We will notify you of
                        significant changes by posting a notice within the application.
                    </p>
                </section>

                <section style={styles.section}>
                    <h2 style={styles.h2}>10. Contact Us</h2>
                    <p>
                        If you have questions about this Privacy Policy or your data, contact the
                        operator of this deployment. This copy uses{' '}
                        <a href="mailto:privacy@example.com" style={styles.link}>privacy@example.com</a>{' '}
                        as a placeholder.
                    </p>
                </section>

                <div style={styles.footer}>
                    <p>© 2026 Jonathan Glass. Licensed under the Apache License, Version 2.0.</p>
                </div>
            </div>
        </div>
    );
}

const styles = {
    wrapper: {
        minHeight: '100vh',
        background: '#f9fafb',
        padding: '40px 48px',
    },
    container: {
        maxWidth: '100%',
        background: '#ffffff',
        borderRadius: '12px',
        border: '1px solid #e5e7eb',
        padding: '40px 48px',
        boxShadow: '0 1px 3px rgba(0,0,0,0.06)',
    },
    backLink: {
        display: 'inline-block',
        marginBottom: '24px',
        color: '#4f46e5',
        textDecoration: 'none',
        fontSize: '14px',
        fontWeight: 500,
    },
    h1: {
        fontSize: '28px',
        fontWeight: 700,
        color: '#111827',
        margin: '0 0 8px 0',
    },
    meta: {
        fontSize: '13px',
        color: '#9ca3af',
        margin: '0 0 32px 0',
    },
    section: {
        marginBottom: '28px',
    },
    h2: {
        fontSize: '18px',
        fontWeight: 600,
        color: '#1f2937',
        margin: '0 0 12px 0',
        paddingBottom: '8px',
        borderBottom: '1px solid #f3f4f6',
    },
    h3: {
        fontSize: '15px',
        fontWeight: 600,
        color: '#374151',
        margin: '16px 0 8px 0',
    },
    list: {
        paddingLeft: '20px',
        margin: '8px 0',
        lineHeight: '1.7',
        color: '#4b5563',
        fontSize: '14px',
    },
    link: {
        color: '#4f46e5',
        textDecoration: 'underline',
    },
    footer: {
        marginTop: '40px',
        paddingTop: '20px',
        borderTop: '1px solid #e5e7eb',
        textAlign: 'center',
        fontSize: '13px',
        color: '#9ca3af',
    },
};
