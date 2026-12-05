"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { getOptimizationJob, getOptimizationEntitlement, startOptimizationJob, cancelOptimizationJob } from "@/lib/api";
import { browserAuth } from "@/lib/supabase";
import type { TripDraft } from "../planning/types";
import { candidateConflicts, coordinatesResolved } from "../planning/candidate-conflicts";
import { LodgingOptions } from "./lodging-options";
import { OpeningHoursLookup } from "./opening-hours-lookup";
import { HOURS_SOURCE_PREFIX } from "./opening-hours-input";
import { ItineraryComparison } from "./itinerary-comparison";
import { activeJob, buildTripEvidence, buildLodgingEvidence, checkedJob, initialEvidence, type DatedEvidenceInput, type EvidenceInput, type JobView, type LodgingInput, type PlanEntitlement } from "./job-input";

const field = "w-full rounded-lg border border-slate-300 bg-white px-2 py-2 text-sm";
const button = "rounded-lg border border-emerald-800 px-3 py-2 text-sm font-medium disabled:opacity-50";
const labels = { queued: "計算待ち", running: "計算中", completed: "計算完了", failed: "計算失敗", cancelled: "取消済み" };

async function tokenFor(ownerId: string) {
  const { data, error } = await browserAuth().auth.getSession();
  if (error || !data.session || data.session.user.id !== ownerId) throw new Error("再度ログインしてください。");
  return data.session.access_token;
}

export function OptimizationPanel({ draft, tripId, revision, ownerId, preview = false, production = false }: {
  draft: TripDraft; tripId: string; revision: number; ownerId: string; preview?: boolean; production?: boolean;
}) {
  const [inputs, setInputs] = useState<Record<string, DatedEvidenceInput[]>>(() =>
    Object.fromEntries(draft.candidates.map((c) => [c.id, [{ ...initialEvidence(c), day: draft.days[0]?.date ?? "" }]])));
  const [lodgingInputs, setLodgingInputs] = useState<Record<string, LodgingInput[]>>(() =>
    Object.fromEntries(draft.days.filter((day) => day.overnight?.mode === "undecided").map((day) => [
      day.date, [{ location: null, source: "" }],
    ])));
  const [entitlement, setEntitlement] = useState<PlanEntitlement | null>(null);
  const [requestedPlans, setRequestedPlans] = useState(1);
  const [job, setJob] = useState<JobView | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const action = useRef(false);
  const epoch = useRef(0);
  const current = { tripId, revision };
  const conflicts = candidateConflicts(draft.candidates);
  const unresolved = draft.candidates.some((candidate) => !coordinatesResolved(candidate.location));
  const eligible = conflicts.size === 0 && !unresolved && draft.days.length > 0 && (draft.transport === "car" || draft.transport === "public_transport") &&
    draft.days.slice(0, -1).every((day) => day.overnight?.mode === "undecided" || (day.overnight?.mode === "booked" && day.overnight.location?.latitude != null && day.overnight.location?.longitude != null)) &&
    draft.candidates.length > 0;
  const rowCount = Object.values(inputs).reduce((sum, rows) => sum + rows.length, 0);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const version = { tripId, revision };
    async function refresh() {
      if (controller.signal.aborted) return;
      const started = epoch.current;
      if (action.current) {
        timer = setTimeout(refresh, 2000);
        return;
      }
      try {
        const token = await tokenFor(ownerId);
        const value = await getOptimizationJob(token, tripId, controller.signal);
        if (controller.signal.aborted || started !== epoch.current) return;
        const next = value === null ? null : checkedJob(value, version);
        if (!next) {
          const access = await getOptimizationEntitlement(token, tripId, controller.signal);
          if (controller.signal.aborted || started !== epoch.current) return;
          setEntitlement(access);
          setRequestedPlans((count) => Math.min(count, access.max_plans));
        }
        setJob(next);
        setLoaded(true);
        setError("");
        if (activeJob(next)) timer = setTimeout(refresh, 2000);
      } catch (err) {
        if (!controller.signal.aborted && started === epoch.current) {
          setLoaded(false);
          setError(err instanceof Error ? err.message : "計算状態の取得に失敗しました。");
        }
      }
    }
    void refresh();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [tripId, revision, ownerId, reload]);

  function edit(id: string, index: number, patch: Partial<DatedEvidenceInput>) {
    setInputs((previous) => ({
      ...previous,
      [id]: previous[id].map((row, i) => {
        if (i !== index) return row;
        const changedHours = (patch.day !== undefined && patch.day !== row.day) ||
          (patch.opens !== undefined && patch.opens !== row.opens) ||
          (patch.closes !== undefined && patch.closes !== row.closes);
        const clearSource = changedHours && patch.source === undefined && row.source.startsWith(HOURS_SOURCE_PREFIX);
        return { ...row, ...(clearSource ? { source: "" } : {}), ...patch };
      }),
    }));
  }
  function remove(id: string, index: number) {
    setInputs((previous) => previous[id].length <= 1 ? previous : ({
      ...previous, [id]: previous[id].filter((_, i) => i !== index),
    }));
  }
  function add(id: string) {
    const candidate = draft.candidates.find((c) => c.id === id);
    if (!candidate) return;
    setInputs((previous) => {
      if (Object.values(previous).reduce((sum, rows) => sum + rows.length, 0) >= 300) return previous;
      return { ...previous, [id]: [...previous[id], { ...initialEvidence(candidate), day: draft.days[0].date }] };
    });
  }

  async function operate(run: () => Promise<JobView>) {
    if (action.current) return;
    action.current = true;
    epoch.current++;
    setBusy(true);
    setError("");
    try {
      const value = await run();
      setJob(value);
      setReload((previous) => previous + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "計算操作に失敗しました。");
      // A lost POST response can still have created a job. Recover instead of retrying blindly.
      setLoaded(false);
    } finally {
      action.current = false;
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!eligible || !loaded || job || action.current || !entitlement || requestedPlans > entitlement.max_plans) return;
    let windows, lodging;
    try {
      windows = buildTripEvidence(draft.candidates, draft.days.map((day) => day.date), inputs);
      lodging = buildLodgingEvidence(draft.days, lodgingInputs);
    } catch (err) {
      setError(err instanceof Error ? err.message : "入力を確認してください。");
      return;
    }
    void operate(async () => checkedJob(
      await startOptimizationJob(await tokenFor(ownerId), tripId, revision, windows, lodging, requestedPlans), current
    ));
  }

  function cancel() {
    if (!job || !activeJob(job)) return;
    const jobId = job.id;
    void operate(async () => checkedJob(
      await cancelOptimizationJob(await tokenFor(ownerId), tripId, jobId), current, jobId
    ));
  }

  return (
    <section id="optimization" className="space-y-3 rounded-xl border border-emerald-200 p-4" aria-label="旅程の計算">
      <h3 className="font-bold">{production ? "旅程を計算する" : `旅程を計算する（${preview ? "検証環境" : "開発用"}）`}</h3>
      <p className="text-xs text-slate-600">保存済みの条件で選択した移動手段の旅程を計算します。予約済みの宿は固定し、未予約の宿は提出候補から選びます。営業時間と評価は確認した値を指定してください。実際の営業を保証するものではありません。</p>
      {draft.transport === "public_transport" && <p className="text-sm text-amber-900">公共交通（時刻表{production ? "" : preview ? "・検証環境" : "・開発検証用"}）：設定済みのOTPと運行日データが必要です。待ち時間を含めて計算します。データ不足や計算上限によって旅程が得られない場合があります。経路データに含まれる場合は駅・停留所名と乗換区間を表示します。</p>}
      {conflicts.size > 0 && <p className="text-sm text-amber-900">同じ施設IDまたは同じ座標の候補があります。候補を確認して再保存してください。</p>}
      {unresolved && <p className="text-sm text-amber-900">位置情報が未確定の候補があります。位置を確認して再保存してください。</p>}
      {!eligible && !conflicts.size && !unresolved && <p className="text-sm text-amber-900">移動手段と訪問候補を設定してください。予約済み宿の位置を確定するか、宿泊先未定を選択して保存してください。</p>}
      <p className="text-xs text-slate-600">{production ? "" : preview ? "検証環境の" : "開発用の"}計算結果は開始依頼から7日間を目安に保持します。期限後は再計算が必要です。</p>
      {!loaded && !error && <p role="status">計算状態を確認中…</p>}
      {error && <p role="alert" className="text-sm text-red-800">{error}</p>}
      <button type="button" className={button} disabled={busy} onClick={() => setReload((n) => n + 1)}>計算状態を更新</button>
      {eligible && loaded && !job && entitlement && <form onSubmit={submit} className="space-y-3">
        {entitlement.max_plans > 1 ? <label className="block text-sm">生成するプラン数
          <select className={field} value={requestedPlans} disabled={busy}
            onChange={(event) => setRequestedPlans(Number(event.target.value))}>
            {Array.from({ length: entitlement.max_plans }, (_, i) => <option key={i + 1} value={i + 1}>{i + 1}案</option>)}
          </select>
        </label> : <p className="text-xs text-slate-600">無料プラン：1案</p>}
        <LodgingOptions days={draft.days} region={draft.region} inputs={lodgingInputs} onChange={setLodgingInputs} busy={busy} />
        <p className="text-xs text-slate-600">希望店舗・食事提案を含む各候補の訪問可能日・営業区間・役割を指定します。各日で昼食と夕食を1回ずつ選びます。評価スコアは0〜100で、昼食・夕食は0です。未入力の日は選択対象になりませんが、休業とは限りません。</p>
        {draft.candidates.map((candidate) => {
          const rows = inputs[candidate.id];
          return <fieldset key={candidate.id} className="space-y-2 rounded-lg border border-slate-200 p-3">
            <legend className="px-1 text-sm font-semibold">{candidate.location.name}</legend>
            {rows.map((value, index) => {
              const meal = value.kind === "lunch" || value.kind === "dinner";
              return <div key={index} className="grid gap-2 border-b border-slate-200 pb-3 sm:grid-cols-2">
              {draft.days.length > 1 && <label className="text-xs">訪問可能日<select className={field} value={value.day} onChange={(e) => edit(candidate.id, index, { day: e.target.value })}>
                {draft.days.map((day) => <option key={day.date} value={day.date}>{day.date}</option>)}
              </select></label>}
              <label className="text-xs">活動の役割<select className={field} required value={value.kind} onChange={(e) => edit(candidate.id, index, { kind: e.target.value as EvidenceInput["kind"] })}>
                <option value="">選択してください</option><option value="sightseeing">観光</option><option value="lunch">昼食</option><option value="dinner">夕食</option><option value="cafe">喫茶・食べ歩き</option>
              </select></label>
              <label className="text-xs">評価スコア<input className={field} type="number" min={0} max={100} step="any" required={!meal} disabled={meal} value={meal ? "0" : value.score} onChange={(e) => edit(candidate.id, index, { score: e.target.value })}/></label>
              <OpeningHoursLookup key={JSON.stringify([candidate.location, value.day])}
                location={candidate.location} day={value.day} disabled={busy}
                onSelect={(patch) => edit(candidate.id, index, patch)}/>
              <label className="text-xs">営業開始<input className={field} type="time" required value={value.opens} onChange={(e) => edit(candidate.id, index, { opens: e.target.value })}/></label>
              <label className="text-xs">営業終了<input className={field} type="text" inputMode="numeric" placeholder="18:00（24:00も可）" pattern="[0-9]{2}:[0-9]{2}" required value={value.closes} onChange={(e) => edit(candidate.id, index, { closes: e.target.value })}/></label>
              <label className="text-xs sm:col-span-2">営業時間の確認元<input className={field} required maxLength={500} value={value.source} onChange={(e) => edit(candidate.id, index, { source: e.target.value })} placeholder="公式サイト・電話など"/></label>
              {rows.length > 1 && <button type="button" className={button} onClick={() => remove(candidate.id, index)} disabled={busy}>この営業区間を削除</button>}
            </div>;
            })}
            <button type="button" className={button} onClick={() => add(candidate.id)} disabled={busy || rowCount >= 300}>営業区間を追加</button>
          </fieldset>;
        })}
        <p className="text-xs text-slate-600">新版の計算を開始すると、この旅行の旧版の進行中ジョブは取り消されます。旧ワーカーが終了してから新版を処理します。</p>
        <button type="submit" className={button + " bg-emerald-800 text-white"} disabled={busy}>最適化を開始</button>
      </form>}
      {loaded && job && <div className="space-y-3">
        <p role="status" className="text-sm font-medium">{labels[job.state]}</p>
        {job.result?.status === "feasible" && (job.requested_plans ?? 1) > 1 &&
          <p className="text-sm">取得したプラン：{job.result.plans.length} / {job.requested_plans}案</p>}
        {activeJob(job) && <button type="button" className={button} disabled={busy} onClick={cancel}>計算を取り消す</button>}
        {job.result && <ItineraryComparison result={job.result} candidates={draft.candidates} travelDays={draft.days} transport={draft.transport} startLocation={draft.start_location} endLocation={draft.end_location} calculated={{ tripId: job.trip_id, revision: job.revision }} current={current} onReplan={() => document.getElementById("trip-conditions")?.scrollIntoView({ behavior: "smooth" })}/>}
        {!activeJob(job) && <p className="text-xs text-slate-600">再計画する場合は条件を見直し、旅行を再保存してください。保持期間内は同じ保存版の計算を重複実行しません。</p>}
      </div>}
    </section>
  );
}
