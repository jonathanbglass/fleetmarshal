import React, { useState, useCallback, useRef, useEffect } from 'react';

/**
 * Toast notification system.
 * 
 * Usage:
 *   const { toasts, addToast, ToastContainer } = useToast();
 *   addToast('Something went wrong', 'error');
 *   addToast('Success!', 'success');
 *   addToast('Retryable error', 'error', () => retryFn());
 *   // render <ToastContainer /> at the bottom of your component
 */

let toastId = 0;

export function useToast() {
    const [toasts, setToasts] = useState([]);

    const addToast = useCallback((message, type = 'error', onRetry = null) => {
        const id = ++toastId;
        setToasts(prev => [...prev, { id, message, type, onRetry }]);
        // Auto-dismiss after 6s (errors linger longer if retryable)
        setTimeout(() => {
            setToasts(prev => prev.filter(t => t.id !== id));
        }, onRetry ? 10000 : 6000);
    }, []);

    const dismissToast = useCallback((id) => {
        setToasts(prev => prev.filter(t => t.id !== id));
    }, []);

    const ToastContainer = () => (
        <div className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 max-w-sm">
            {toasts.map(t => (
                <div
                    key={t.id}
                    className={`flex items-start gap-3 p-4 rounded-lg shadow-lg text-sm animate-slide-in ${t.type === 'error' ? 'bg-red-50 border border-red-200 text-red-800' :
                            t.type === 'success' ? 'bg-green-50 border border-green-200 text-green-800' :
                                'bg-blue-50 border border-blue-200 text-blue-800'
                        }`}
                >
                    <span className="mt-0.5">
                        {t.type === 'error' ? '✕' : t.type === 'success' ? '✓' : 'ℹ'}
                    </span>
                    <div className="flex-1">
                        <p>{t.message}</p>
                        {t.onRetry && (
                            <button
                                onClick={() => { dismissToast(t.id); t.onRetry(); }}
                                className="mt-2 text-xs font-semibold underline hover:no-underline"
                            >
                                Retry
                            </button>
                        )}
                    </div>
                    <button
                        onClick={() => dismissToast(t.id)}
                        className="text-gray-400 hover:text-gray-600 text-lg leading-none"
                    >
                        ×
                    </button>
                </div>
            ))}
        </div>
    );

    return { toasts, addToast, ToastContainer };
}
