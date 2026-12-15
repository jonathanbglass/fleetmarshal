import React, { useEffect, useState, useMemo } from 'react';
import { client } from '../api/client';

const Settings = () => {
    const [settings, setSettings] = useState([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState(null);
    const [sortConfig, setSortConfig] = useState({ key: 'severity', direction: 'descending' });

    useEffect(() => {
        client.get('/settings')
            .then(data => {
                setSettings(data);
                setLoading(false);
            })
            .catch(error => {
                console.error('Error fetching settings:', error);
                setError('Failed to load settings. Ensure backend is running.');
                setLoading(false);
            });
    }, []);

    const sortedSettings = useMemo(() => {
        let sortableItems = [...settings];
        if (sortConfig.key !== null) {
            sortableItems.sort((a, b) => {
                let aValue = a[sortConfig.key];
                let bValue = b[sortConfig.key];

                // Custom sort for severity
                if (sortConfig.key === 'severity') {
                    const severityOrder = { 'Critical': 4, 'High': 3, 'Medium': 2, 'Low': 1, 'Info': 0 };
                    aValue = severityOrder[aValue] || 0;
                    bValue = severityOrder[bValue] || 0;
                } else if (typeof aValue === 'string') {
                    aValue = aValue.toLowerCase();
                    bValue = bValue.toLowerCase();
                }

                if (aValue < bValue) {
                    return sortConfig.direction === 'ascending' ? -1 : 1;
                }
                if (aValue > bValue) {
                    return sortConfig.direction === 'ascending' ? 1 : -1;
                }
                return 0;
            });
        }
        return sortableItems;
    }, [settings, sortConfig]);

    const requestSort = (key) => {
        let direction = 'ascending';
        if (sortConfig.key === key && sortConfig.direction === 'ascending') {
            direction = 'descending';
        }
        setSortConfig({ key, direction });
    };

    const SortIcon = ({ columnKey }) => {
        if (sortConfig.key !== columnKey) {
            return <span className="text-gray-300 ml-1">↕</span>;
        }
        return sortConfig.direction === 'ascending' ?
            <span className="text-indigo-600 ml-1">↑</span> :
            <span className="text-indigo-600 ml-1">↓</span>;
    };

    const HeaderCell = ({ label, columnKey }) => (
        <th
            scope="col"
            className="px-6 py-4 cursor-pointer hover:bg-gray-200 transition-colors select-none"
            onClick={() => requestSort(columnKey)}
        >
            <div className="flex items-center">
                {label}
                <SortIcon columnKey={columnKey} />
            </div>
        </th>
    );

    if (loading) return <div className="p-4">Loading settings...</div>;
    if (error) return <div className="p-4 text-red-500">{error}</div>;

    return (
        <div className="container mx-auto p-4">
            <h1 className="text-2xl font-bold mb-4">Approved Security Settings</h1>
            <p className="mb-4 text-gray-600">
                These settings are derived from the AWS Well-Architected Framework and are used as the baseline for compliance checks.
            </p>

            <div className="overflow-x-auto shadow-md sm:rounded-lg">
                <table className="min-w-full text-left text-sm font-light">
                    <thead className="border-b bg-gray-100 font-medium text-gray-700">
                        <tr>
                            <HeaderCell label="Category" columnKey="category" />
                            <HeaderCell label="Name" columnKey="name" />
                            <HeaderCell label="Description" columnKey="description" />
                            <HeaderCell label="Severity" columnKey="severity" />
                            <HeaderCell label="Reference" columnKey="reference" />
                        </tr>
                    </thead>
                    <tbody>
                        {sortedSettings.map((setting) => (
                            <tr
                                key={setting.id}
                                className="border-b transition duration-300 ease-in-out hover:bg-neutral-100 bg-white"
                            >
                                <td className="whitespace-nowrap px-6 py-4 font-medium">{setting.category}</td>
                                <td className="whitespace-nowrap px-6 py-4 font-bold">{setting.name}</td>
                                <td className="px-6 py-4">{setting.description}</td>
                                <td className="whitespace-nowrap px-6 py-4">
                                    <span className={`px-2 inline-flex text-xs leading-5 font-semibold rounded-full ${setting.severity === 'Critical' ? 'bg-red-100 text-red-800' :
                                        setting.severity === 'High' ? 'bg-orange-100 text-orange-800' :
                                            setting.severity === 'Medium' ? 'bg-yellow-100 text-yellow-800' :
                                                'bg-green-100 text-green-800'
                                        }`}>
                                        {setting.severity}
                                    </span>
                                </td>
                                <td className="whitespace-nowrap px-6 py-4 text-gray-500">{setting.reference}</td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
            <div className="mt-2 text-xs text-gray-500 text-right">
                Showing {sortedSettings.length} entries
            </div>
        </div>
    );
};

export default Settings;
