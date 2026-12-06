import { lazy, Suspense } from 'react'
import type { Scene3DProps } from './Scene3D'

// three.js + drei are a large chunk. Loading them through React.lazy keeps them
// out of the initial bundle and off the critical path: the page paints first and
// the scene fades in on its own Suspense boundary (also see App's route-level
// Suspense, which this inner boundary keeps intact).
const Scene3D = lazy(() => import('./Scene3D'))

export default function Scene3DLazy(props: Scene3DProps) {
  return (
    <Suspense fallback={null}>
      <Scene3D {...props} />
    </Suspense>
  )
}
