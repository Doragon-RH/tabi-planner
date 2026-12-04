import { ApiHealth } from "@/components/api-health";

export default function Home() {
  return (
    <main className="mx-auto flex min-h-screen max-w-3xl flex-col justify-center gap-8 px-6 py-16">
      <div className="text-sm font-semibold tracking-widest text-emerald-800">
        tabi-planner / 開発用
      </div>
      <h1 className="text-4xl leading-tight font-bold tracking-tight sm:text-5xl">
        ツアーの手軽さを、<br />自由旅行に。
      </h1>
      <p className="max-w-xl text-lg leading-relaxed">
        行きたい場所を見つけ、限られた時間で自分好みの旅へ。
        こちらは初期開発用の画面です。旅程作成機能は今後実装します。
      </p>
      <ApiHealth />
    </main>
  );
}
