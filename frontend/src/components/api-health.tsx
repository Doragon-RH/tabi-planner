"use client";

import { useState } from "react";
import { getHealth } from "@/lib/api";

type State = "idle" | "loading" | "ok" | "error";

export function ApiHealth() {
  const [state, setState] = useState<State>("idle");

  async function check() {
    setState("loading");
    try {
      await getHealth();
      setState("ok");
    } catch {
      setState("error");
    }
  }

  const messages: Record<State, string> = {
    idle: "APIはまだ確認していません。",
    loading: "接続を確認中...",
    ok: "FastAPIとの接続に成功しました。",
    error: "接続できません。バックエンドの起動とAPI URLを確認してください。",
  };

  return (
    <section className="rounded-xl border border-emerald-900/20 bg-white p-6">
      <h2 className="font-semibold">開発環境の疎通確認</h2>
      <p className="my-3 text-sm" role="status">{messages[state]}</p>
      <button
        type="button"
        onClick={check}
        disabled={state === "loading"}
        className="rounded-lg bg-emerald-800 px-4 py-2 text-white disabled:opacity-50"
      >
        API接続を確認
      </button>
    </section>
  );
}
