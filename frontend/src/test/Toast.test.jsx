import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, act } from '@testing-library/react';
import { useToast } from '../components/Toast';

// Test harness that exposes the hook's API
function ToastHarness({ onMount }) {
    const toast = useToast();
    // Expose the API to tests via a ref-like callback
    if (onMount) onMount(toast);
    return <toast.ToastContainer />;
}

describe('useToast', () => {
    beforeEach(() => {
        vi.useFakeTimers();
    });

    afterEach(() => {
        vi.useRealTimers();
    });

    it('renders no toasts initially', () => {
        render(<ToastHarness onMount={() => { }} />);
        expect(screen.queryByText(/./)).not.toBeInTheDocument();
    });

    it('displays a success toast', () => {
        let api;
        render(<ToastHarness onMount={(t) => { api = t; }} />);
        act(() => {
            api.addToast('Operation successful', 'success');
        });
        expect(screen.getByText('Operation successful')).toBeInTheDocument();
    });

    it('displays an error toast', () => {
        let api;
        render(<ToastHarness onMount={(t) => { api = t; }} />);
        act(() => {
            api.addToast('Something went wrong', 'error');
        });
        expect(screen.getByText('Something went wrong')).toBeInTheDocument();
    });

    it('shows the correct icon for success', () => {
        let api;
        render(<ToastHarness onMount={(t) => { api = t; }} />);
        act(() => {
            api.addToast('Done!', 'success');
        });
        expect(screen.getByText('✓')).toBeInTheDocument();
    });

    it('shows the correct icon for error', () => {
        let api;
        render(<ToastHarness onMount={(t) => { api = t; }} />);
        act(() => {
            api.addToast('Fail!', 'error');
        });
        expect(screen.getByText('✕')).toBeInTheDocument();
    });

    it('auto-dismisses non-retryable toasts after 6 seconds', () => {
        let api;
        render(<ToastHarness onMount={(t) => { api = t; }} />);
        act(() => {
            api.addToast('Temporary message', 'success');
        });
        expect(screen.getByText('Temporary message')).toBeInTheDocument();
        act(() => {
            vi.advanceTimersByTime(6100);
        });
        expect(screen.queryByText('Temporary message')).not.toBeInTheDocument();
    });

    it('auto-dismisses retryable toasts after 10 seconds', () => {
        let api;
        const retryFn = vi.fn();
        render(<ToastHarness onMount={(t) => { api = t; }} />);
        act(() => {
            api.addToast('Retryable error', 'error', retryFn);
        });
        expect(screen.getByText('Retryable error')).toBeInTheDocument();
        // Still present at 6s
        act(() => {
            vi.advanceTimersByTime(6100);
        });
        expect(screen.getByText('Retryable error')).toBeInTheDocument();
        // Gone at 10s
        act(() => {
            vi.advanceTimersByTime(4000);
        });
        expect(screen.queryByText('Retryable error')).not.toBeInTheDocument();
    });

    it('shows a Retry button for retryable toasts', () => {
        let api;
        render(<ToastHarness onMount={(t) => { api = t; }} />);
        act(() => {
            api.addToast('Network error', 'error', () => { });
        });
        expect(screen.getByText('Retry')).toBeInTheDocument();
    });

    it('does not show a Retry button for non-retryable toasts', () => {
        let api;
        render(<ToastHarness onMount={(t) => { api = t; }} />);
        act(() => {
            api.addToast('Simple message', 'success');
        });
        expect(screen.queryByText('Retry')).not.toBeInTheDocument();
    });

    it('supports multiple simultaneous toasts', () => {
        let api;
        render(<ToastHarness onMount={(t) => { api = t; }} />);
        act(() => {
            api.addToast('Message 1', 'success');
            api.addToast('Message 2', 'error');
            api.addToast('Message 3', 'info');
        });
        expect(screen.getByText('Message 1')).toBeInTheDocument();
        expect(screen.getByText('Message 2')).toBeInTheDocument();
        expect(screen.getByText('Message 3')).toBeInTheDocument();
    });
});
