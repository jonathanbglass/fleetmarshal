import React, { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';

const GTM_ID = 'GTM-TFK3MG4K';
const CONSENT_KEY = 'fm_cookie_consent';

function loadGTM() {
    if (window._gtmLoaded) return;
    window._gtmLoaded = true;

    // GTM inline script
    (function (w, d, s, l, i) {
        w[l] = w[l] || [];
        w[l].push({ 'gtm.start': new Date().getTime(), event: 'gtm.js' });
        var f = d.getElementsByTagName(s)[0],
            j = d.createElement(s),
            dl = l !== 'dataLayer' ? '&l=' + l : '';
        j.async = true;
        j.src = 'https://www.googletagmanager.com/gtm.js?id=' + i + dl;
        f.parentNode.insertBefore(j, f);
    })(window, document, 'script', 'dataLayer', GTM_ID);

    // GTM noscript iframe
    const ns = document.createElement('noscript');
    const iframe = document.createElement('iframe');
    iframe.src = `https://www.googletagmanager.com/ns.html?id=${GTM_ID}`;
    iframe.height = '0';
    iframe.width = '0';
    iframe.style.display = 'none';
    iframe.style.visibility = 'hidden';
    ns.appendChild(iframe);
    document.body.insertBefore(ns, document.body.firstChild);
}

export default function CookieConsent() {
    const [visible, setVisible] = useState(false);
    const [showDetails, setShowDetails] = useState(false);
    const [analytics, setAnalytics] = useState(true);

    useEffect(() => {
        const stored = localStorage.getItem(CONSENT_KEY);
        if (stored === 'accepted') {
            loadGTM();
        } else if (!stored) {
            setVisible(true);
        }
        // 'rejected' — do nothing
    }, []);

    const accept = () => {
        localStorage.setItem(CONSENT_KEY, 'accepted');
        loadGTM();
        setVisible(false);
    };

    const reject = () => {
        localStorage.setItem(CONSENT_KEY, 'rejected');
        setVisible(false);
    };

    const savePreferences = () => {
        if (analytics) {
            accept();
        } else {
            reject();
        }
    };

    // Allow re-opening from footer
    useEffect(() => {
        window.__openCookiePreferences = () => {
            const stored = localStorage.getItem(CONSENT_KEY);
            setAnalytics(stored === 'accepted');
            setShowDetails(true);
            setVisible(true);
        };
        return () => { delete window.__openCookiePreferences; };
    }, []);

    if (!visible) return null;

    return (
        <div style={styles.overlay}>
            <div style={styles.banner}>
                <div style={styles.content}>
                    <div style={{ flex: 1 }}>
                        <h3 style={styles.title}>🍪 Cookie Preferences</h3>
                        <p style={styles.text}>
                            We use cookies to understand how FleetMarshal is used and improve the experience.
                            No personal data is tracked beyond basic usage analytics.
                            See our <Link to="/privacy" style={styles.link}>Privacy Policy</Link> for details.
                        </p>

                        {showDetails && (
                            <div style={styles.details}>
                                <label style={styles.toggle}>
                                    <input type="checkbox" checked disabled />
                                    <span><strong>Essential</strong> — Required for authentication and app functionality</span>
                                </label>
                                <label style={styles.toggle}>
                                    <input
                                        type="checkbox"
                                        checked={analytics}
                                        onChange={(e) => setAnalytics(e.target.checked)}
                                    />
                                    <span><strong>Analytics</strong> — Google Tag Manager for page views and feature usage</span>
                                </label>
                            </div>
                        )}
                    </div>

                    <div style={styles.buttons}>
                        {!showDetails && (
                            <button onClick={() => setShowDetails(true)} style={styles.manageBtn}>
                                Manage
                            </button>
                        )}
                        <button onClick={reject} style={styles.rejectBtn}>
                            Reject
                        </button>
                        {showDetails ? (
                            <button onClick={savePreferences} style={styles.acceptBtn}>
                                Save Preferences
                            </button>
                        ) : (
                            <button onClick={accept} style={styles.acceptBtn}>
                                Accept All
                            </button>
                        )}
                    </div>
                </div>
            </div>
        </div>
    );
}

const styles = {
    overlay: {
        position: 'fixed',
        bottom: 0,
        left: 0,
        right: 0,
        zIndex: 9999,
        padding: '16px',
        pointerEvents: 'none',
    },
    banner: {
        maxWidth: '800px',
        margin: '0 auto',
        background: '#ffffff',
        border: '1px solid #e5e7eb',
        borderRadius: '12px',
        boxShadow: '0 -4px 24px rgba(0,0,0,0.12)',
        padding: '20px 24px',
        pointerEvents: 'all',
    },
    content: {
        display: 'flex',
        flexDirection: 'column',
        gap: '16px',
    },
    title: {
        margin: '0 0 8px 0',
        fontSize: '16px',
        fontWeight: 600,
        color: '#111827',
    },
    text: {
        margin: 0,
        fontSize: '14px',
        color: '#6b7280',
        lineHeight: '1.5',
    },
    link: {
        color: '#4f46e5',
        textDecoration: 'underline',
    },
    details: {
        marginTop: '12px',
        padding: '12px',
        background: '#f9fafb',
        borderRadius: '8px',
        display: 'flex',
        flexDirection: 'column',
        gap: '8px',
    },
    toggle: {
        display: 'flex',
        alignItems: 'center',
        gap: '8px',
        fontSize: '13px',
        color: '#374151',
        cursor: 'pointer',
    },
    buttons: {
        display: 'flex',
        justifyContent: 'flex-end',
        gap: '8px',
        flexWrap: 'wrap',
    },
    manageBtn: {
        padding: '8px 16px',
        fontSize: '13px',
        fontWeight: 500,
        color: '#6b7280',
        background: 'transparent',
        border: '1px solid #d1d5db',
        borderRadius: '8px',
        cursor: 'pointer',
    },
    rejectBtn: {
        padding: '8px 16px',
        fontSize: '13px',
        fontWeight: 500,
        color: '#374151',
        background: '#f3f4f6',
        border: '1px solid #d1d5db',
        borderRadius: '8px',
        cursor: 'pointer',
    },
    acceptBtn: {
        padding: '8px 16px',
        fontSize: '13px',
        fontWeight: 600,
        color: '#ffffff',
        background: '#4f46e5',
        border: 'none',
        borderRadius: '8px',
        cursor: 'pointer',
    },
};
