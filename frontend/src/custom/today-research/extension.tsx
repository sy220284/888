import { lazy } from 'react'
import { IconReview } from '@/components/BrandIcons'
import type { FrontendExtension } from '@/extensions/types'

const Page = lazy(() => import('./Page'))
const extension: FrontendExtension = {
  id: 'official.today-research',
  apiVersion: 1,
  routes: [{ id: 'today-research', path: '/today-research', component: Page }],
  navigation: [{ id: 'today-research', routeId: 'today-research', label: '今日研究', icon: IconReview }],
}

export default extension
