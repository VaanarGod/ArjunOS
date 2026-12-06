import { motion } from 'framer-motion'
import { Link } from 'react-router-dom'
import Section from '../components/ui/Section'
import Scene3D from '../components/three/Scene3DLazy'
import { DOWNLOAD_URL, MIN_MACOS, setupSteps } from '../data/content'
import { Download, RotateCcw } from 'lucide-react'

export default function Setup() {
  return (
    <>
      <div className="fixed inset-0 z-0"><Scene3D variant="blueprint" /></div>
      <div className="relative z-10">
        <Section>
          <div className="max-w-2xl">
            <p className="text-sm font-medium uppercase tracking-[0.2em] text-cyan">Setup</p>
            <h1 className="mt-4 font-display text-4xl font-semibold tracking-tight text-white sm:text-5xl">
              From download to first answer.
            </h1>
            <p className="mt-5 text-gray-400">
              Open the disk image, drag ArjunOS to Applications and open it. The setup wizard does the rest:
              it installs what is missing, explains each permission, and checks everything works before you start.
              Needs {MIN_MACOS}. Downloads only happen on the steps that say so, and you can pause or skip them.
            </p>
            <a href={DOWNLOAD_URL} className="mt-8 inline-flex items-center gap-2 rounded-xl bg-cyan px-5 py-2.5 text-sm font-semibold text-void hover:bg-ice">
              <Download size={16} /> Download the .dmg
            </a>
          </div>
        </Section>

        <Section className="pt-0">
          <ol className="relative space-y-4 border-l border-cyan/20 pl-8">
            {setupSteps.map((step, i) => (
              <motion.li
                key={step.title}
                initial={{ opacity: 0, x: -12 }}
                whileInView={{ opacity: 1, x: 0 }}
                viewport={{ once: true }}
                transition={{ delay: i * 0.05, duration: 0.4 }}
                className="relative rounded-2xl border border-white/5 bg-[#080808]/90 p-6"
              >
                <span className="absolute -left-[45px] top-6 flex h-7 w-7 items-center justify-center rounded-full border border-cyan/40 bg-void font-mono text-xs text-cyan">
                  {i + 1}
                </span>
                <h2 className="font-display text-lg font-semibold text-white">{step.title}</h2>
                <p className="mt-1 text-sm text-gray-400">{step.body}</p>
              </motion.li>
            ))}
          </ol>

          <div className="mt-10 flex items-start gap-4 rounded-2xl border border-cyan/15 bg-white/[0.02] p-6">
            <RotateCcw size={18} className="mt-0.5 shrink-0 text-cyan" />
            <p className="text-sm text-gray-400">
              Something changed, or you skipped a step? <span className="text-white">Settings → Diagnostics → Run setup again</span> walks
              through it once more and skips anything already done. See <Link to="/whats-new" className="text-cyan hover:text-ice">what's new</Link> for
              everything else in this release.
            </p>
          </div>
        </Section>
      </div>
    </>
  )
}
