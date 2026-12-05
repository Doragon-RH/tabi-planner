"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import type { Session } from "@supabase/supabase-js";
import { accountEnrollmentEnabled, authConfigured, browserAuth } from "@/lib/supabase";
import { AccountEnrollment, type EnrollmentMode } from "./account-enrollment";
import { configuredOptimizationMode } from "@/lib/optimization-mode";
import { TripDeletedCleanupError, createTrip, deleteTrip, listTrips, readTrip, updateTrip, type StoredTrip, type TripSummary } from "@/lib/api";
import type { TripDraft } from "./types";
import { OptimizationPanel } from "../itinerary/optimization-panel";

const optimizationEnabled = configuredOptimizationMode !== "disabled";

const button = "rounded-lg border border-emerald-800 px-3 py-2 text-sm font-medium disabled:opacity-50";
const input = "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm";
type SavedVersion = { id: string; revision: number; snapshot: string };

export function TripLibrary({ draft, onReplace, onReset }: {
  draft: TripDraft;
  onReplace: (draft: TripDraft) => void;
  onReset: () => void;
}) {
  const configured = authConfigured();
  const [session, setSession] = useState<Session | null>(null);
  const [enrollment, setEnrollment] = useState<EnrollmentMode | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [saved, setSaved] = useState<SavedVersion | null>(null);
  const [trips, setTrips] = useState<TripSummary[]>([]);
  const [offset, setOffset] = useState(0);
  const [preview, setPreview] = useState<StoredTrip | null>(null);
  const owner = useRef<string | null>(null);
  const generation = useRef(0);
  const lock = useRef(false);
  const snapshot = JSON.stringify(draft);

  useEffect(() => {
    if (!configured) return;
    const { data: { subscription } } = browserAuth().auth.onAuthStateChange((_event, next) => {
      const nextOwner = next?.user.id ?? null;
      if (owner.current !== nextOwner) {
        const previous = owner.current;
        owner.current = nextOwner;
        generation.current++;
        lock.current = false;
        setBusy(false);
        setSaved(null);
        setTrips([]);
        setOffset(0);
        setPreview(null);
        setMessage("");
        // Clear data from a previous authenticated account before another can open it.
        if (previous !== null) onReset();
      }
      setSession(next);
    });
    return () => { subscription.unsubscribe(); generation.current++; lock.current = false; };
  }, [configured, onReset]);

  async function perform(task: (token: string, stillCurrent: () => boolean) => Promise<void>) {
    if (lock.current || !session) return;
    const expectedOwner = session.user.id;
    const version = generation.current;
    const stillCurrent = () => generation.current === version && owner.current === expectedOwner;
    lock.current = true;
    setBusy(true);
    setMessage("");
    try {
      const { data, error } = await browserAuth().auth.getSession();
      const token = data.session?.access_token;
      if (!stillCurrent()) return;
      if (error || !token || data.session?.user.id !== expectedOwner) throw new Error("再度ログインしてください。");
      await task(token, stillCurrent);
    } catch (error) {
      if (stillCurrent()) setMessage(error instanceof Error ? error.message : "操作に失敗しました。");
    } finally {
      if (stillCurrent()) { lock.current = false; setBusy(false); }
    }
  }

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setMessage("");
    try {
      const { error } = await browserAuth().auth.signInWithPassword({ email: email.trim(), password });
      if (error) setMessage("ログインできませんでした。入力内容をご確認ください。");
    } catch {
      setMessage("認証サービスに接続できませんでした。");
    } finally {
      setPassword("");
      lock.current = false;
      setBusy(false);
    }
  }

  async function signOut() {
    if (lock.current || !window.confirm("ログアウトします。未保存の旅行内容は失われます。よろしいですか？")) return;
    lock.current = true;
    setBusy(true);
    setMessage("");
    try {
      const { error } = await browserAuth().auth.signOut({ scope: "local" });
      if (error) setMessage("ログアウト処理を確認できませんでした。");
    } catch {
      setMessage("ログアウト処理に失敗しました。");
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  function save(asNew: boolean) {
    void perform(async (token, current) => {
      const result = !asNew && saved
        ? await updateTrip(token, saved.id, saved.revision, draft)
        : await createTrip(token, draft);
      if (!current()) return;
      if (result.owner_id !== owner.current) throw new Error("保存結果の利用者が一致しません。");
      setSaved({ id: result.id, revision: result.revision, snapshot });
      setMessage("旅行の下書きを保存しました。");
    });
  }
  function refresh(nextOffset: number) {
    void perform(async (token, current) => {
      const result = await listTrips(token, nextOffset);
      if (!current()) return;
      setTrips(result);
      setOffset(nextOffset);
      setMessage(result.length ? "保存済み旅行を取得しました。" : "このページに保存済み旅行はありません。");
    });
  }
  function previewTrip(id: string) {
    void perform(async (token, current) => {
      const result = await readTrip(token, id);
      if (!current()) return;
      if (result.owner_id !== owner.current) throw new Error("旅行の利用者が一致しません。");
      setPreview(result);
    });
  }
  function openTrip(trip: StoredTrip) {
    if (trip.owner_id !== owner.current || !window.confirm("現在の入力をこの保存済み旅行に置き換えます。よろしいですか？")) return;
    onReplace(trip.draft);
    setSaved({ id: trip.id, revision: trip.revision, snapshot: JSON.stringify(trip.draft) });
    setPreview(null);
    setMessage("保存済み旅行を開きました。");
  }
  function removeTrip(trip: TripSummary) {
    if (!window.confirm("この保存済み旅行を削除しますか？")) return;
    void perform(async (token, current) => {
      let warning = "";
      try {
        await deleteTrip(token, trip.id, trip.revision);
      } catch (error) {
        if (!(error instanceof TripDeletedCleanupError)) throw error;
        // The saved trip is already gone, even though local job cleanup failed.
        warning = error.message;
      }
      if (!current()) return;
      setTrips((items) => items.filter((item) => item.id !== trip.id));
      if (saved?.id === trip.id) setSaved(null);
      if (preview?.id === trip.id) setPreview(null);
      setMessage(warning || "保存済み旅行を削除しました。現在の入力は残っています。");
    });
  }

  return (
    <section id="my-trips" className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5">
      <h2 className="text-lg font-bold">マイ旅行</h2>
      {!configured ? <p className="text-sm text-slate-600">認証・保存サービスは未設定です。ログインせずに旅行条件を入力できます。</p> : !session ? (
        enrollment ? <AccountEnrollment mode={enrollment} onClose={() => setEnrollment(null)} /> :
        <form onSubmit={signIn} className="space-y-3">
          <p className="text-sm text-slate-600">ログインすると旅行の下書きを保存できます。{!accountEnrollmentEnabled && "現在は作成済みの検証用アカウントに対応しています。"}</p>
          <div className="grid gap-2 sm:grid-cols-2">
            <label className="text-sm">メールアドレス<input className={input} type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
            <label className="text-sm">パスワード<input className={input} type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></label>
          </div>
          <button className={button} disabled={busy} type="submit">ログイン</button>
          {accountEnrollmentEnabled && <div className="flex flex-wrap gap-2">
            <button className={button} disabled={busy} type="button" onClick={() => { setPassword(""); setMessage(""); setEnrollment("signup"); }}>新規登録</button>
            <button className={button} disabled={busy} type="button" onClick={() => { setPassword(""); setMessage(""); setEnrollment("reset"); }}>パスワードを忘れた場合</button>
          </div>}
        </form>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <p className="mr-auto text-sm text-slate-600">ログイン中</p>
            <button className={button} type="button" disabled={busy} onClick={signOut}>ログアウト</button>
          </div>
          <p className="text-sm">{saved ? (saved.snapshot === snapshot ? "保存済み" : "未保存の変更あり") : "新しい旅行（未保存）"}</p>
          <div className="flex flex-wrap gap-2">
            <button className={button} type="button" disabled={busy} onClick={() => save(false)}>旅行を保存</button>
            {saved && <button className={button} type="button" disabled={busy} onClick={() => save(true)}>別の旅行として保存</button>}
            <button className={button} type="button" disabled={busy} onClick={() => refresh(0)}>保存済み旅行を取得</button>
          </div>
          {trips.map((trip) => (
            <div key={trip.id} className="flex flex-wrap items-center gap-2 border-t border-slate-200 pt-2">
              <span className="mr-auto text-sm font-medium">{trip.title || "名称未設定の旅行"}</span>
              <button className={button} disabled={busy} type="button" onClick={() => previewTrip(trip.id)}>読み込み</button>
              <button className={button} disabled={busy} type="button" onClick={() => removeTrip(trip)}>削除</button>
            </div>
          ))}
          {(offset > 0 || trips.length === 20) && <div className="flex gap-2">
            <button className={button} type="button" disabled={busy || offset === 0} onClick={() => refresh(Math.max(0, offset - 20))}>前へ</button>
            <button className={button} type="button" disabled={busy || trips.length < 20 || offset >= 10000} onClick={() => refresh(offset + 20)}>次へ</button>
          </div>}
          {preview && <div className="rounded-lg bg-emerald-50 p-3 text-sm">
            <p className="font-semibold">{preview.draft.title || "名称未設定の旅行"}</p>
            <p>訪問候補 {preview.draft.candidates.length}件</p>
            <button type="button" className={button + " mt-2"} disabled={busy} onClick={() => openTrip(preview)}>この旅行を開く</button>
            <button type="button" className={button + " ml-2 mt-2"} onClick={() => setPreview(null)}>キャンセル</button>
          </div>}
        </>
      )}
      {optimizationEnabled && session && saved && (saved.snapshot === snapshot ? (
        <OptimizationPanel key={session.user.id + ":" + saved.id + ":" + saved.revision}
          draft={draft} ownerId={session.user.id} tripId={saved.id} revision={saved.revision}
          preview={configuredOptimizationMode === "preview"} production={configuredOptimizationMode === "production"} />
      ) : <p role="status" className="text-sm text-amber-900">旅行条件が変更されたため、以前の計算結果は表示しません。再保存してください。</p>)}
      {message && <p role="status" className="text-sm text-slate-700">{message}</p>}
      <p className="text-xs text-slate-500">ログインセッションはこのページ内のみ保持します。未保存の入力は再読み込みで失われます。</p>
    </section>
  );
}
