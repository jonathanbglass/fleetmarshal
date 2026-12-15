import React from 'react';
import { Link } from 'react-router-dom';

const Landing = () => {
    return (
        <div className="bg-white min-h-screen font-sans text-gray-900">
            {/* Navigation */}
            <nav className="flex items-center justify-between px-6 py-4 max-w-7xl mx-auto">
                <div className="flex items-center gap-2">
                    <div className="w-8 h-8 bg-indigo-600 rounded-lg flex items-center justify-center">
                        <svg className="w-5 h-5 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z" />
                        </svg>
                    </div>
                    <span className="text-xl font-bold tracking-tight text-gray-900">FleetMarshal</span>
                </div>
                <div className="hidden md:flex items-center gap-8">
                    <a href="#features" className="text-sm font-medium text-gray-600 hover:text-indigo-600 transition-colors">Features</a>
                    <a href="#security" className="text-sm font-medium text-gray-600 hover:text-indigo-600 transition-colors">Security</a>
                </div>
                <div className="hidden md:flex items-center gap-4">
                    <Link to="/signup" className="px-5 py-2.5 text-sm font-medium text-white bg-indigo-600 rounded-full hover:bg-indigo-700 transition-all shadow-lg shadow-indigo-200">
                        Sign up
                    </Link>
                    <Link to="/login" className="px-5 py-2.5 text-sm font-medium text-gray-700 border border-gray-200 rounded-full hover:bg-gray-50 transition-all">
                        Sign In
                    </Link>
                </div>
            </nav>

            {/* Hero Section */}
            <section className="relative pt-20 pb-32 overflow-hidden">
                <div className="absolute inset-0 bg-gradient-to-br from-indigo-50 via-white to-purple-50 -z-10" />
                <div className="max-w-7xl mx-auto px-6 grid lg:grid-cols-2 gap-12 items-center">
                    <div className="text-center lg:text-left">
                        <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-indigo-100 text-indigo-700 text-xs font-semibold mb-6">
                            <span className="w-2 h-2 rounded-full bg-indigo-600 animate-pulse"></span>
                            Now supporting AWS Control Tower
                        </div>
                        <h1 className="text-5xl lg:text-6xl font-extrabold tracking-tight text-gray-900 mb-6 leading-tight">
                            One dashboard. <br />
                            <span className="text-transparent bg-clip-text bg-gradient-to-r from-indigo-600 to-purple-600">Every AWS Organization.</span>
                        </h1>
                        <p className="text-xl font-semibold text-gray-700 mb-4 max-w-2xl mx-auto lg:mx-0">
                            Uniform security, zero exceptions.
                        </p>
                        <p className="text-lg text-gray-600 mb-8 max-w-2xl mx-auto lg:mx-0 leading-relaxed">
                            Centrally manage security and compliance across multiple AWS Organizations—something native tools can't do. Scan every account, remediate misconfigurations in one click, and enforce identical controls everywhere.
                        </p>
                        <div className="flex flex-col sm:flex-row items-center gap-4 justify-center lg:justify-start">
                            <Link to="/signup" className="w-full sm:w-auto px-8 py-3.5 text-base font-semibold text-white bg-indigo-600 rounded-lg hover:bg-indigo-700 transition-all shadow-xl hover:shadow-2xl hover:-translate-y-0.5">
                                Sign up
                            </Link>
                            <Link to="/iam-setup" className="w-full sm:w-auto px-8 py-3.5 text-base font-semibold text-gray-700 bg-white border border-gray-200 rounded-lg hover:bg-gray-50 transition-all">
                                View Documentation
                            </Link>
                        </div>
                        <div className="mt-10 flex items-center justify-center lg:justify-start gap-6 text-gray-400">
                            <span>Trusted by security teams at</span>
                            <div className="flex gap-4 opacity-60 grayscale">
                                {/* Placeholders for logos */}
                                <div className="font-bold text-lg">ACME Corp</div>
                                <div className="font-bold text-lg">Globex</div>
                                <div className="font-bold text-lg">Soylent</div>
                            </div>
                        </div>
                    </div>
                    <div className="relative">
                        <div className="absolute -inset-1 bg-gradient-to-r from-indigo-500 to-purple-600 rounded-2xl blur opacity-30 animate-tilt"></div>
                        <div className="relative bg-white rounded-2xl shadow-2xl border border-gray-100 overflow-hidden">
                            {/* Mock UI for Hero */}
                            <div className="bg-gray-50 border-b px-4 py-3 flex items-center gap-2">
                                <div className="w-3 h-3 rounded-full bg-red-500"></div>
                                <div className="w-3 h-3 rounded-full bg-yellow-500"></div>
                                <div className="w-3 h-3 rounded-full bg-green-500"></div>
                                <div className="ml-4 bg-white px-3 py-1 rounded text-xs text-gray-500 flex-1 text-center">fleetmarshal.app</div>
                            </div>
                            <div className="p-6 space-y-4">
                                <div className="flex items-center justify-between">
                                    <h3 className="font-bold text-gray-800">Security Score</h3>
                                    <span className="text-green-600 font-bold bg-green-50 px-2 py-1 rounded">98% Secure</span>
                                </div>
                                <div className="h-2 bg-gray-100 rounded-full overflow-hidden">
                                    <div className="h-full bg-indigo-600 w-[98%]"></div>
                                </div>
                                <div className="grid grid-cols-2 gap-4 mt-4">
                                    <div className="p-4 bg-indigo-50 rounded-lg">
                                        <div className="text-2xl font-bold text-indigo-600">12</div>
                                        <div className="text-xs text-indigo-800 font-medium">Active Accounts</div>
                                    </div>
                                    <div className="p-4 bg-green-50 rounded-lg">
                                        <div className="text-2xl font-bold text-green-600">0</div>
                                        <div className="text-xs text-green-800 font-medium">Critical Issues</div>
                                    </div>
                                </div>
                                <div className="space-y-2 mt-2">
                                    {[1, 2, 3].map(i => (
                                        <div key={i} className="flex items-center gap-3 p-2 hover:bg-gray-50 rounded transition-colors">
                                            <div className="w-6 h-6 rounded bg-green-100 text-green-600 flex items-center justify-center text-xs">✓</div>
                                            <div className="h-2 bg-gray-200 rounded w-24"></div>
                                            <div className="h-2 bg-gray-100 rounded w-full"></div>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
            </section>

            {/* CSPP Section */}
            <section className="py-20 bg-gray-900 text-white relative overflow-hidden">
                <div className="absolute inset-0 bg-[radial-gradient(ellipse_at_center,_var(--tw-gradient-stops))] from-indigo-900/40 via-gray-900 to-gray-900 -z-10"></div>
                <div className="max-w-4xl mx-auto px-6 text-center">
                    <h2 className="text-3xl md:text-4xl font-extrabold mb-8 tracking-tight">
                        Moving beyond basic visibility to <span className="text-indigo-400">Posture Protection</span>
                    </h2>
                    <p className="text-lg md:text-xl text-gray-300 leading-relaxed text-justify">
                        The industry standard of Cloud Security Posture Management (CSPM) fundamentally falls short: it monitors for issues and detects misconfigurations only after they have been introduced. To truly secure our environments, we must shift to Cloud Security Posture Protection (CSPP). CSPP represents a commitment to doing security the right way by embedding preventative controls into the entire development lifecycle. By combining rigorous deployment processes with hardened security components—like automated compliance checks and architecture blueprints—CSPP stops misconfigurations at their source, moving organizations beyond mere visibility to actively defending the cloud from the ground up.
                    </p>
                </div>
            </section>

            {/* Features Section */}
            <section id="features" className="py-24 bg-white">
                <div className="max-w-7xl mx-auto px-6">
                    <div className="text-center mb-16">
                        <h2 className="text-indigo-600 font-semibold tracking-wide uppercase text-sm">Features</h2>
                        <h3 className="mt-2 text-3xl leading-8 font-extrabold tracking-tight text-gray-900 sm:text-4xl">
                            Everything you need to secure your cloud
                        </h3>
                        <p className="mt-4 max-w-2xl text-xl text-gray-500 mx-auto">
                            Comprehensive visibility and control across all your AWS Organizations' security posture.
                        </p>
                    </div>

                    <div className="grid md:grid-cols-3 gap-12">
                        {[
                            {
                                title: "Automated Scanning",
                                desc: "Continuous scanning of all member accounts against CIS benchmarks and custom security policies.",
                                icon: (
                                    <svg className="w-6 h-6 text-indigo-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" /></svg>
                                )
                            },
                            {
                                title: "One-Click Remediation",
                                desc: "Fix critical vulnerabilities instantly with automated remediation actions directly from the dashboard.",
                                icon: (
                                    <svg className="w-6 h-6 text-indigo-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M13 10V3L4 14h7v7l9-11h-7z" /></svg>
                                )
                            },
                            {
                                title: "Multi-Account Support",
                                desc: "Seamlessly manage hundreds of AWS accounts with Cross-Account IAM Roles and Organization integration.",
                                icon: (
                                    <svg className="w-6 h-6 text-indigo-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4" /></svg>
                                )
                            }
                        ].map((feature, idx) => (
                            <div key={idx} className="relative p-8 bg-gray-50 rounded-2xl border border-gray-100 hover:border-indigo-100 hover:shadow-lg transition-all">
                                <div className="absolute top-0 left-0 -mt-4 -ml-4 w-12 h-12 bg-white rounded-xl shadow-md flex items-center justify-center border border-gray-100">
                                    {feature.icon}
                                </div>
                                <h4 className="mt-4 text-xl font-bold text-gray-900">{feature.title}</h4>
                                <p className="mt-2 text-gray-600 leading-relaxed">
                                    {feature.desc}
                                </p>
                            </div>
                        ))}
                    </div>
                </div>
            </section>

            {/* Footer */}
            <footer className="bg-gray-900 text-white py-12 border-t border-gray-800">
                <div className="max-w-7xl mx-auto px-6 grid md:grid-cols-4 gap-8">
                    <div className="col-span-2">
                        <div className="flex items-center gap-2 mb-4">
                            <span className="text-xl font-bold">FleetMarshal</span>
                        </div>
                        <p className="text-gray-400 text-sm max-w-sm">
                            The modern standard for multi-cloud security governance. Built for speed, designed for compliance.
                        </p>
                    </div>
                    <div>
                        <h5 className="font-bold mb-4 text-gray-200">Product</h5>
                        <ul className="space-y-2 text-sm text-gray-400">
                            <li><a href="#" className="hover:text-white">Features</a></li>
                            <li><a href="#" className="hover:text-white">Security</a></li>
                            <li><a href="#" className="hover:text-white">Integrations</a></li>
                        </ul>
                    </div>
                    <div>
                        <h5 className="font-bold mb-4 text-gray-200">Resources</h5>
                        <ul className="space-y-2 text-sm text-gray-400">
                            <li><Link to="/iam-setup" className="hover:text-white">Documentation</Link></li>
                            <li><Link to="/privacy" className="hover:text-white">Privacy Policy</Link></li>
                            <li><a href="#" className="hover:text-white">Status</a></li>
                        </ul>
                    </div>
                </div>
                <div className="max-w-7xl mx-auto px-6 mt-12 pt-8 border-t border-gray-800 text-center text-sm text-gray-500">
                    &copy; 2026 Jonathan Glass. Apache License 2.0.
                </div>
            </footer>
        </div>
    );
};

export default Landing;
