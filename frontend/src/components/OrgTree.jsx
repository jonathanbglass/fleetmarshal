import React from 'react';

/**
 * Recursive AWS Organizations tree.
 * Pass selectedIds + onToggleAccount to make ACCOUNT nodes selectable.
 */
export default function OrgTree({ nodes, selectedIds, onToggleAccount, highlightIds }) {
    if (!nodes) return null;
    const selected = selectedIds instanceof Set ? selectedIds : new Set(selectedIds || []);
    const highlight = highlightIds instanceof Set ? highlightIds : new Set(highlightIds || []);

    return (
        <ul className="pl-4 border-l border-gray-200">
            {nodes.map(node => (
                <li key={node.id} className="mb-2">
                    <div className={`flex items-center flex-wrap gap-2 ${highlight.has(node.id) ? 'bg-amber-50 rounded px-1' : ''}`}>
                        {node.type === 'ACCOUNT' && onToggleAccount && (
                            <input
                                type="checkbox"
                                className="rounded border-gray-300"
                                checked={selected.has(node.id)}
                                onChange={() => onToggleAccount(node)}
                            />
                        )}
                        <span className={`px-2 py-0.5 rounded text-xs font-bold ${node.type === 'ROOT' ? 'bg-purple-100 text-purple-800' :
                            node.type === 'OU' ? 'bg-blue-100 text-blue-800' : 'bg-gray-100 text-gray-800'
                            }`}>
                            {node.type}
                        </span>
                        <span className="font-medium text-gray-900">{node.name}</span>
                        <span className="text-gray-400 text-sm">({node.id})</span>
                        {node.type === 'ACCOUNT' && typeof node.reachable === 'boolean' && (
                            <span className={`px-2 py-0.5 rounded-full text-xs font-bold ${node.reachable ? 'bg-green-100 text-green-800' : 'bg-red-100 text-red-800'}`}>
                                {node.reachable ? 'Reachable' : 'Unreachable'}
                            </span>
                        )}
                    </div>
                    {node.children && node.children.length > 0 && (
                        <OrgTree
                            nodes={node.children}
                            selectedIds={selected}
                            onToggleAccount={onToggleAccount}
                            highlightIds={highlight}
                        />
                    )}
                </li>
            ))}
        </ul>
    );
}
