import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import AlertDialog from '../components/AlertDialog';

describe('AlertDialog', () => {
    const defaultProps = {
        open: true,
        onClose: vi.fn(),
        onConfirm: vi.fn(),
        title: 'Delete this item?',
        description: 'This action cannot be undone.',
    };

    afterEach(() => {
        vi.restoreAllMocks();
    });

    describe('visibility', () => {
        it('renders nothing when open is false', () => {
            const { container } = render(<AlertDialog {...defaultProps} open={false} />);
            expect(container.innerHTML).toBe('');
        });

        it('renders the dialog when open is true', () => {
            render(<AlertDialog {...defaultProps} />);
            expect(screen.getByRole('alertdialog')).toBeInTheDocument();
        });
    });

    describe('content', () => {
        it('displays the title and description', () => {
            render(<AlertDialog {...defaultProps} />);
            expect(screen.getByText('Delete this item?')).toBeInTheDocument();
            expect(screen.getByText('This action cannot be undone.')).toBeInTheDocument();
        });

        it('uses default title when none provided', () => {
            render(<AlertDialog open={true} onClose={vi.fn()} onConfirm={vi.fn()} />);
            expect(screen.getByText('Are you sure?')).toBeInTheDocument();
        });

        it('uses custom button labels', () => {
            render(
                <AlertDialog
                    {...defaultProps}
                    confirmLabel="Yes, delete"
                    cancelLabel="Never mind"
                />
            );
            expect(screen.getByText('Yes, delete')).toBeInTheDocument();
            expect(screen.getByText('Never mind')).toBeInTheDocument();
        });

        it('uses default button labels when none provided', () => {
            render(<AlertDialog {...defaultProps} />);
            expect(screen.getByText('Continue')).toBeInTheDocument();
            expect(screen.getByText('Cancel')).toBeInTheDocument();
        });
    });

    describe('interactions', () => {
        it('calls onConfirm when confirm button is clicked', () => {
            const onConfirm = vi.fn();
            render(<AlertDialog {...defaultProps} onConfirm={onConfirm} />);
            fireEvent.click(screen.getByText('Continue'));
            expect(onConfirm).toHaveBeenCalledTimes(1);
        });

        it('calls onClose when cancel button is clicked', () => {
            const onClose = vi.fn();
            render(<AlertDialog {...defaultProps} onClose={onClose} />);
            fireEvent.click(screen.getByText('Cancel'));
            expect(onClose).toHaveBeenCalledTimes(1);
        });

        it('calls onClose when the overlay is clicked', () => {
            const onClose = vi.fn();
            render(<AlertDialog {...defaultProps} onClose={onClose} />);
            // The overlay is the backdrop div with bg-black/60
            const overlay = document.querySelector('.bg-black\\/60');
            fireEvent.click(overlay);
            expect(onClose).toHaveBeenCalledTimes(1);
        });

        it('calls onClose when Escape key is pressed', () => {
            const onClose = vi.fn();
            render(<AlertDialog {...defaultProps} onClose={onClose} />);
            fireEvent.keyDown(document, { key: 'Escape' });
            expect(onClose).toHaveBeenCalledTimes(1);
        });
    });

    describe('variants', () => {
        it('applies destructive styling to confirm button', () => {
            render(<AlertDialog {...defaultProps} variant="destructive" />);
            const confirmBtn = screen.getByText('Continue');
            expect(confirmBtn.className).toContain('bg-red-600');
        });

        it('applies default styling to confirm button', () => {
            render(<AlertDialog {...defaultProps} variant="default" />);
            const confirmBtn = screen.getByText('Continue');
            expect(confirmBtn.className).toContain('bg-indigo-600');
        });
    });

    describe('accessibility', () => {
        it('has correct ARIA attributes', () => {
            render(<AlertDialog {...defaultProps} />);
            const dialog = screen.getByRole('alertdialog');
            expect(dialog).toHaveAttribute('aria-modal', 'true');
            expect(dialog).toHaveAttribute('aria-labelledby', 'alert-dialog-title');
            expect(dialog).toHaveAttribute('aria-describedby', 'alert-dialog-desc');
        });

        it('sets body overflow to hidden when open', () => {
            render(<AlertDialog {...defaultProps} />);
            expect(document.body.style.overflow).toBe('hidden');
        });

        it('restores body overflow when closed', () => {
            const { rerender } = render(<AlertDialog {...defaultProps} />);
            expect(document.body.style.overflow).toBe('hidden');
            rerender(<AlertDialog {...defaultProps} open={false} />);
            expect(document.body.style.overflow).toBe('');
        });
    });
});
