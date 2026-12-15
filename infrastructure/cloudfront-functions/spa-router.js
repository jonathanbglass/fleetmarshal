// CloudFront Function: SPA Router (Viewer Request)
// Rewrites client-side routes to /index.html so that React Router
// handles them. Actual file requests (assets, images) pass through.
function handler(event) {
    var request = event.request;
    var uri = request.uri;

    // If the URI has a file extension, it's a real asset — pass through
    if (uri.includes('.')) {
        return request;
    }

    // If the URI is exactly '/', pass through (DefaultRootObject handles it)
    if (uri === '/') {
        return request;
    }

    // Everything else is a client-side route — rewrite to /index.html
    request.uri = '/index.html';
    return request;
}
