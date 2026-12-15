// CloudFront Function: Security Headers (Viewer Response)
// Injects hardened HTTP security headers on every response.
function handler(event) {
    var response = event.response;
    var headers = response.headers;

    // HSTS — enforce HTTPS for 2 years, include subdomains, allow preload list
    headers['strict-transport-security'] = {
        value: 'max-age=63072000; includeSubDomains; preload'
    };

    // Content-Security-Policy. Replace YOUR_API_ID with the API Gateway id
    // from `serverless deploy`, and add any report-download bucket you use.
    // - self: the site origin
    // - API Gateway and Cognito: browser calls from the SPA
    headers['content-security-policy'] = {
        value: [
            "default-src 'self'",
            "script-src 'self' https://www.googletagmanager.com",
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data: blob: https://www.googletagmanager.com",
            "font-src 'self'",
            "connect-src 'self' https://YOUR_API_ID.execute-api.us-east-1.amazonaws.com https://cognito-idp.us-east-1.amazonaws.com https://*.amazoncognito.com https://www.google-analytics.com https://*.google-analytics.com https://*.analytics.google.com https://*.googletagmanager.com",
            "frame-src https://www.googletagmanager.com",
            "frame-ancestors 'none'",
            "base-uri 'self'",
            "form-action 'self' https://*.amazoncognito.com"
        ].join('; ')
    };

    // Prevent MIME-type sniffing
    headers['x-content-type-options'] = { value: 'nosniff' };

    // Prevent clickjacking
    headers['x-frame-options'] = { value: 'DENY' };

    // Control referrer information
    headers['referrer-policy'] = { value: 'strict-origin-when-cross-origin' };

    // Restrict browser features not used by this app
    headers['permissions-policy'] = {
        value: 'camera=(), microphone=(), geolocation=(), payment=()'
    };

    // Prevent caching of HTML pages (assets have hashed filenames)
    var uri = event.request.uri;
    if (!uri.includes('.') || uri.endsWith('.html')) {
        headers['cache-control'] = { value: 'no-cache, no-store, must-revalidate' };
    }

    return response;
}
