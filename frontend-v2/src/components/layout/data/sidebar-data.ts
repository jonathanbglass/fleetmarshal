import {
  Building2,
  GitCompare,
  LayoutDashboard,
  Settings,
  Shield,
  ShieldAlert,
} from 'lucide-react'
import { type SidebarData } from '../types'

export const sidebarData: SidebarData = {
  user: {
    name: 'Example operator',
    email: 'operator@example.com',
    avatar: '',
  },
  teams: [
    {
      name: 'FleetMarshal',
      logo: Shield,
      plan: 'Example tenant',
    },
  ],
  navGroups: [
    {
      title: 'Overview',
      items: [
        {
          title: 'Dashboard',
          url: '/',
          icon: LayoutDashboard,
        },
      ],
    },
    {
      title: 'Organizations',
      items: [
        {
          title: 'Accounts',
          url: '/accounts',
          icon: Building2,
        },
      ],
    },
    {
      title: 'Governance',
      items: [
        {
          title: 'Findings',
          url: '/findings',
          icon: ShieldAlert,
        },
        {
          title: 'Drift',
          url: '/drift',
          icon: GitCompare,
        },
      ],
    },
    {
      title: 'Other',
      items: [
        {
          title: 'Settings',
          url: '/settings',
          icon: Settings,
        },
      ],
    },
  ],
}
