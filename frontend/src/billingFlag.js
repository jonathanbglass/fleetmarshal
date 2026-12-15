/** True unless this build set VITE_BILLING_ENABLED=false. */
export function isBillingEnabled() {
    return import.meta.env.VITE_BILLING_ENABLED !== 'false';
}
