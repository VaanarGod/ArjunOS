import { motion } from 'framer-motion'
import { Link } from 'react-router-dom'
import Section from '../components/ui/Section'
import Scene3D from '../components/three/Scene3DLazy'
import { APP_VERSION, DOWNLOAD_URL, whatsNew } from '../data/content'
import { Wand2, MessageSquare, History, Mic, Shield, Sparkles, ArrowRight, Download } from 'lucide-react'

const iconMap = { Wand2, MessageSquare, History, Mic, Shield, Sparkles } as const

export default function WhatsNew() {
  return (
    <>
      <div className="fixed inset-0 z-0"><Scene3D variant="launch" /></div>
      <div className="relative z-10">
        <Section>
          <div className="max-w-2xl">
            <p className="text-sm font-medium uppercase tracking-[0.2em] text-cyan">What's new</p>
            <h1 className="mt-4 font-display text-4xl font-semibold tracking-tight text-white sm:text-5xl">
              ArjunOS {APP_VERSION}
            </h1>
            <p className="mt-5 text-gray-400">
              A morning brief by email, answers from your own knowledge with sources, meeting follow-ups, a context
              bar, Connectors, an iPhone that stays in sync, and a much faster app. Everything still runs on your Mac.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <a href={DOWNLOAD_URL} className="inline-flex items-center gap-2 rounded-xl bg-cyan px-5 py-2.5 text-sm font-semibold text-void hover:bg-ice">
                <Download size={16} /> Download {APP_VERSION}
              </a>
              <Link to="/changelog" className="inline-flex items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-5 py-2.5 text-sm font-semibold text-white hover:border-cyan/30">
                Full changelog
              </Link>
            </div>
          </div>
        </Section>

        <Section className="pt-0">
          <div className="grid gap-6 md:grid-cols-2">
            {whatsNew.map((item, i) => {
              const Icon = iconMap[item.icon as keyof typeof iconMap] ?? Sparkles
              const link = 'link' in item ? item.link : undefined
              return (
                <motion.div
                  key={item.id}
                  id={item.id}
                  initial={{ opacity: 0, y: 20 }}
                  whileInView={{ opacity: 1, y: 0 }}
                  viewport={{ once: true }}
                  transition={{ delay: i * 0.06, duration: 0.45 }}
                  className={`rounded-3xl border border-white/10 bg-[#050505]/95 p-8 backdrop-blur-xl transition-colors hover:border-cyan/30 ${i === 0 ? 'md:col-span-2' : ''}`}
                >
                  <div className="flex items-center gap-3">
                    <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-white/10 bg-white/5 text-cyan">
                      <Icon size={20} />
                    </div>
                    <h2 className="font-display text-2xl font-semibold text-white">{item.title}</h2>
                  </div>
                  <p className="mt-4 text-sm text-gray-300">{item.summary}</p>
                  <ul className="mt-4 space-y-2 text-sm text-gray-400">
                    {item.points.map((p) => (
                      <li key={p} className="flex items-start gap-2">
                        <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-cyan" />
                        {p}
                      </li>
                    ))}
                  </ul>
                  {link && (
                    <Link to={link.to} className="mt-6 inline-flex items-center gap-2 text-sm font-semibold text-cyan hover:text-ice">
                      {link.label} <ArrowRight size={14} />
                    </Link>
                  )}
                </motion.div>
              )
            })}
          </div>
        </Section>
      </div>
    </>
  )
}
