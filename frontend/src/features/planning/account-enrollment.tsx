"use client";

import { useRef, useState, type FormEvent } from "react";
import { enrollmentAuth } from "@/lib/supabase";

export type EnrollmentMode = "signup" | "reset";
const input = "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm";
const button = "rounded-lg border border-emerald-800 px-3 py-2 text-sm font-medium disabled:opacity-50";

export function AccountEnrollment({ mode, onClose }: { mode: EnrollmentMode; onClose: () => void }) {
  const [phase, setPhase] = useState<"request" | "code" | "done">("request");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const lock = useRef(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (lock.current || phase === "done") return;
    lock.current = true;
    setBusy(true);
    setMessage("");
    const address = email.trim();
    try {
      const auth = enrollmentAuth().auth;
      if (phase === "request") {
        if (mode === "signup") {
          const { data } = await auth.signUp({ email: address, password });
          if (data.session) {
            // Email confirmation must be enabled in the reviewed deployment.
            await auth.signOut({ scope: "local" });
            setMessage("登録設定を確認できませんでした。運営者にお問い合わせください。");
            return;
          }
        } else {
          await auth.resetPasswordForEmail(address);
        }
        // Use the same visible response whether or not the address exists.
        setEmail(address);
        setPhase("code");
        setMessage("対象のメールアドレスに確認コードが送信される場合があります。メールをご確認ください。");
        return;
      }

      const { data, error } = await auth.verifyOtp({
        email: address, token: code.trim(), type: mode === "signup" ? "email" : "recovery",
      });
      if (error || !data.session) {
        setMessage("確認コードを確認できませんでした。期限と入力内容をご確認ください。");
        return;
      }
      // The temporary session is isolated from the travel client even during recovery.
      let changed = mode === "signup";
      let signedOut = false;
      try {
        if (mode === "reset") {
          const result = await auth.updateUser({ password });
          changed = !result.error;
        }
      } finally {
        const result = await auth.signOut({ scope: mode === "reset" && changed ? "global" : "local" });
        signedOut = !result.error;
      }
      if (!changed) {
        setPhase("request");
        setMessage("パスワードを更新できませんでした。最初からお試しください。");
        return;
      }
      setPhase("done");
      setMessage(mode === "signup"
        ? "メール確認が完了しました。ログイン画面に戻ってログインしてください。"
        : signedOut
          ? "パスワードを更新しました。新しいパスワードでログインしてください。"
          : "パスワードを更新しました。以前のセッションの終了を確認できませんでした。");
    } catch {
      setMessage("認証サービスとの通信を確認できませんでした。時間をおいてお試しください。");
    } finally {
      setPassword("");
      setCode("");
      lock.current = false;
      setBusy(false);
    }
  }

  const signup = mode === "signup";
  const needsPassword = (phase === "request" && signup) || (phase === "code" && !signup);
  return <form onSubmit={submit} className="space-y-3">
    <h3 className="font-semibold">{signup ? "新規アカウント登録" : "パスワードの再設定"}</h3>
    {phase !== "done" && <>
      <label className="block text-sm">メールアドレス<input className={input} type="email" autoComplete="email"
        required maxLength={254} readOnly={phase === "code" || busy} value={email} onChange={e => setEmail(e.target.value)} /></label>
      {phase === "code" && <label className="block text-sm">メール確認コード<input className={input}
        inputMode="numeric" autoComplete="one-time-code" required pattern="[0-9]{6}" maxLength={6}
        disabled={busy} value={code} onChange={e => setCode(e.target.value)} /></label>}
      {needsPassword && <label className="block text-sm">新しいパスワード（12文字以上）<input className={input}
        type="password" autoComplete="new-password" required minLength={12} maxLength={128}
        disabled={busy} value={password} onChange={e => setPassword(e.target.value)} /></label>}
      <button type="submit" disabled={busy} className={button}>
        {phase === "request" ? "確認コードを送信" : signup ? "メールを確認" : "パスワードを更新"}
      </button>
    </>}
    <button type="button" disabled={busy} className={button} onClick={onClose}>ログイン画面に戻る</button>
    {message && <p role="status" className="text-sm text-slate-700">{message}</p>}
  </form>;
}
