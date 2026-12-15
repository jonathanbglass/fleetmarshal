import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

/**
 * Compact ⋯ menu for secondary row actions.
 * Keep primary actions as siblings; put secondary/destructive items here.
 * Optional `tooltip` (or `title`) on each item: native title + hover chip.
 */
export default function RowActionsMenu({ label = 'More actions', items = [], align = 'right' }) {
    const [open, setOpen] = useState(false);
    const rootRef = useRef(null);

    useEffect(() => {
        if (!open) return undefined;
        const onDoc = (e) => {
            if (rootRef.current && !rootRef.current.contains(e.target)) {
                setOpen(false);
            }
        };
        const onKey = (e) => {
            if (e.key === 'Escape') setOpen(false);
        };
        document.addEventListener('mousedown', onDoc);
        document.addEventListener('keydown', onKey);
        return () => {
            document.removeEventListener('mousedown', onDoc);
            document.removeEventListener('keydown', onKey);
        };
    }, [open]);

    if (!items.length) return null;

    return (
        <div className="relative inline-block text-left" ref={rootRef}>
            <button
                type="button"
                aria-haspopup="menu"
                aria-expanded={open}
                aria-label={label}
                onClick={() => setOpen((v) => !v)}
                className="rounded px-2 py-0.5 text-xs font-bold text-gray-600 hover:bg-gray-100 hover:text-gray-900"
            >
                ⋯
            </button>
            {open && (
                <div
                    role="menu"
                    className={[
                        'absolute z-20 mt-1 w-48 rounded-md border border-gray-200 bg-white py-1 shadow-lg',
                        align === 'right' ? 'right-0' : 'left-0',
                    ].join(' ')}
                >
                    {items.map((item) => {
                        if (item.separator) {
                            return <div key={item.key || 'sep'} className="my-1 border-t border-gray-100" role="separator" />;
                        }
                        const tip = item.tooltip || item.title;
                        const className = [
                            'group/item relative block w-full px-3 py-2 text-left text-xs font-medium',
                            item.destructive
                                ? 'text-red-600 hover:bg-red-50'
                                : 'text-gray-700 hover:bg-gray-50',
                            item.disabled ? 'cursor-not-allowed opacity-50' : '',
                        ].join(' ');

                        // Visual-only tip (aria-hidden); accessible text stays on title=
                        const tipEl = tip ? (
                            <span
                                aria-hidden="true"
                                className={[
                                    'pointer-events-none absolute top-1/2 z-30 hidden w-52 -translate-y-1/2 rounded bg-gray-900 px-2 py-1.5 text-[11px] font-normal leading-snug text-white shadow-lg sm:group-hover/item:block',
                                    align === 'right' ? 'right-full mr-2' : 'left-full ml-2',
                                ].join(' ')}
                            >
                                {tip}
                            </span>
                        ) : null;

                        if (item.to) {
                            return (
                                <Link
                                    key={item.key || item.label}
                                    to={item.to}
                                    role="menuitem"
                                    title={tip}
                                    className={className}
                                    onClick={(e) => {
                                        if (item.disabled) {
                                            e.preventDefault();
                                            return;
                                        }
                                        setOpen(false);
                                    }}
                                >
                                    {item.label}
                                    {tipEl}
                                </Link>
                            );
                        }

                        return (
                            <button
                                key={item.key || item.label}
                                type="button"
                                role="menuitem"
                                title={tip}
                                disabled={item.disabled}
                                className={className}
                                onClick={() => {
                                    if (item.disabled) return;
                                    setOpen(false);
                                    if (item.onClick) item.onClick();
                                }}
                            >
                                {item.label}
                                {tipEl}
                            </button>
                        );
                    })}
                </div>
            )}
        </div>
    );
}
