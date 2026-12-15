import React, { useEffect, useRef } from 'react';

/**
 * AlertDialog – a shadcn/ui-inspired confirmation dialog.
 *
 * Props:
 *   open          – boolean, controls visibility
 *   onClose       – called when the user cancels (Cancel btn, Escape, overlay click)
 *   onConfirm     – called when the user confirms
 *   title         – dialog title string
 *   description   – dialog description string (supports JSX)
 *   confirmLabel  – label for the confirm button (default: "Continue")
 *   cancelLabel   – label for the cancel button  (default: "Cancel")
 *   variant       – "default" | "destructive" (changes confirm button color)
 *   children      – optional custom body (e.g. scope checkboxes); rendered under description
 *   confirmDisabled – disable the confirm button when true
 */
export default function AlertDialog({
    open,
    onClose,
    onConfirm,
    title = 'Are you sure?',
    description = '',
    confirmLabel = 'Continue',
    cancelLabel = 'Cancel',
    variant = 'default',
    children = null,
    confirmDisabled = false,
}) {
    const confirmRef = useRef(null);
    const dialogRef = useRef(null);

    // Focus the confirm button when the dialog opens
    useEffect(() => {
        if (open && confirmRef.current) {
            confirmRef.current.focus();
        }
    }, [open]);

    // Close on Escape
    useEffect(() => {
        if (!open) return;
        const handler = (e) => {
            if (e.key === 'Escape') onClose();
        };
        document.addEventListener('keydown', handler);
        return () => document.removeEventListener('keydown', handler);
    }, [open, onClose]);

    // Prevent body scroll while open
    useEffect(() => {
        if (open) {
            document.body.style.overflow = 'hidden';
        } else {
            document.body.style.overflow = '';
        }
        return () => { document.body.style.overflow = ''; };
    }, [open]);

    if (!open) return null;

    const confirmBtnClass =
        variant === 'destructive'
            ? 'bg-red-600 text-white hover:bg-red-700 focus:ring-red-500'
            : 'bg-indigo-600 text-white hover:bg-indigo-700 focus:ring-indigo-500';

    return (
        <div
            className="fixed inset-0 z-[60] flex items-center justify-center"
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="alert-dialog-title"
            aria-describedby="alert-dialog-desc"
        >
            {/* Overlay */}
            <div
                className="absolute inset-0 bg-black/60 backdrop-blur-sm"
                style={{ animation: 'alertDialogFadeIn 150ms ease-out' }}
                onClick={onClose}
            />

            {/* Content */}
            <div
                ref={dialogRef}
                className="relative bg-white rounded-xl shadow-2xl w-full max-w-lg mx-4 p-6"
                style={{ animation: 'alertDialogSlideIn 200ms ease-out' }}
            >
                {/* Icon */}
                <div className="flex items-center justify-center w-12 h-12 rounded-full bg-amber-100 mx-auto mb-4">
                    <svg className="w-6 h-6 text-amber-600" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                        <path strokeLinecap="round" strokeLinejoin="round" d="M12 9v2m0 4h.01M5.07 19h13.86c1.54 0 2.5-1.67 1.73-3L13.73 4c-.77-1.33-2.69-1.33-3.46 0L3.34 16c-.77 1.33.19 3 1.73 3z" />
                    </svg>
                </div>

                {/* Title */}
                <h2
                    id="alert-dialog-title"
                    className="text-lg font-semibold text-gray-900 text-center"
                >
                    {title}
                </h2>

                {/* Description */}
                {description && (
                    <div
                        id="alert-dialog-desc"
                        className="mt-2 text-sm text-gray-500 text-center leading-relaxed"
                    >
                        {description}
                    </div>
                )}

                {children && (
                    <div className="mt-4 text-left">
                        {children}
                    </div>
                )}

                {/* Footer */}
                <div className="mt-6 flex gap-3 justify-center">
                    <button
                        onClick={onClose}
                        className="px-4 py-2 text-sm font-medium text-gray-700 bg-white border border-gray-300 rounded-lg hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-gray-400 transition-colors"
                    >
                        {cancelLabel}
                    </button>
                    <button
                        ref={confirmRef}
                        onClick={onConfirm}
                        disabled={confirmDisabled}
                        className={`px-4 py-2 text-sm font-medium rounded-lg focus:outline-none focus:ring-2 focus:ring-offset-2 transition-colors disabled:opacity-50 disabled:cursor-not-allowed ${confirmBtnClass}`}
                    >
                        {confirmLabel}
                    </button>
                </div>
            </div>
        </div>
    );
}
