import { ApiHealth } from "@/components/api-health";
import { TripPlanner } from "@/features/planning/trip-planner";

export default function Home() {
  const hosted = process.env.TABI_STATIC_EXPORT === "1";
  const preview = process.env.TABI_HOSTED_BUILD === "preview";
  return (
    <>
      <header className="border-b border-emerald-900/10 bg-white">
        <div className="mx-auto flex max-w-4xl items-center justify-between gap-4 px-5 py-4">
          <span className="text-lg font-bold tracking-tight text-emerald-900">tabi-planner</span>
          {(!hosted || preview) && <span className="rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-600">{preview ? "検証版" : "開発版"}</span>}
        </div>
      </header>
      <main className="mx-auto max-w-4xl px-5 pb-16 pt-9 sm:pt-14">
        <div className="mb-8">
          <p className="text-xs font-semibold tracking-wider text-emerald-800">自分だけの旅行プラン</p>
          <h1 className="mt-3 text-3xl font-bold tracking-tight leading-tight sm:text-5xl">ツアーの手軽さを、<br />自由旅行に。</h1>
          <p className="mt-4 max-w-2xl text-base leading-relaxed text-slate-600">行きたい場所を自由に集めて、希望を選ぶ。限られた時間に合う旅を組み立てるための第一歩。</p>
        </div>
        <TripPlanner />
        {!hosted && <details className="mt-8">
          <summary className="cursor-pointer text-sm text-slate-600">開発者向け API疎通確認</summary>
          <div className="mt-3"><ApiHealth /></div>
        </details>}
      </main>
    </>
  );
}
