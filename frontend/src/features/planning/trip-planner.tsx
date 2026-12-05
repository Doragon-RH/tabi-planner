"use client";

import { useCallback, useState, type FormEvent, type ReactNode } from "react";
import { validateTrip, type SearchPlace } from "@/lib/api";
import { configuredOptimizationMode } from "@/lib/optimization-mode";
import { PlaceSearch } from "./place-search";
import { MealSuggestions } from "./meal-suggestions";
import { AiRecommendations } from "./ai-recommendations";
import { LocationEditor } from "./location-editor";
import { TripLibrary } from "./trip-library";
import { CandidateMap } from "./candidate-map";
import { candidateConflicts, coordinatesResolved } from "./candidate-conflicts";
import {
  buildDays, categoryLabels, defaultDwell, emptyDraft, emptyLocation,
  MAX_CANDIDATES, MAX_TRIP_DAYS, priorityLabels,
  type Candidate, type Category, type DraftValidation, type Location, type Priority,
  type TravelDay, type TripDraft,
} from "./types";

const field = "mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-sm text-slate-900 outline-none focus:border-emerald-700 focus:ring-2 focus:ring-emerald-700/20";
const secondary = "rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-50 disabled:opacity-50";
const primary = "rounded-lg bg-emerald-800 px-5 py-3 text-sm font-semibold text-white hover:bg-emerald-900 disabled:opacity-50";

function Panel({ step, title, description, children }: { step: string; title: string; description: string; children: ReactNode }) {
  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-7">
      <p className="text-xs font-bold tracking-wider text-emerald-800">{step}</p>
      <h2 className="mt-1 text-xl font-bold text-slate-900">{title}</h2>
      <p className="mb-5 mt-2 text-sm leading-relaxed text-slate-600">{description}</p>
      {children}
    </section>
  );
}

export function TripPlanner() {
  const [draft, setDraft] = useState<TripDraft>(emptyDraft);
  const [newName, setNewName] = useState("");
  const [newCategory, setNewCategory] = useState<Category>("sightseeing");
  const [pending, setPending] = useState(false);
  const [validation, setValidation] = useState<{ snapshot: string; result: DraftValidation } | null>(null);
  const [error, setError] = useState<{ snapshot: string; message: string } | null>(null);
  const replaceDraft = useCallback((value: TripDraft) => {
    setDraft(value);
    setValidation(null);
    setError(null);
  }, []);
  const resetDraft = useCallback(() => replaceDraft(emptyDraft()), [replaceDraft]);
  const snapshot = JSON.stringify(draft);
  const result = validation?.snapshot === snapshot ? validation.result : null;
  const errorMessage = error?.snapshot === snapshot ? error.message : null;
  const conflicts = candidateConflicts(draft.candidates);
  const counts = {
    must: draft.candidates.filter((c) => c.priority === "must").length,
    want: draft.candidates.filter((c) => c.priority === "want").length,
    interested: draft.candidates.filter((c) => c.priority === "interested").length,
  };

  function update(patch: Partial<TripDraft>) {
    setDraft((prev) => ({ ...prev, ...patch }));
  }
  function changeDate(key: "date_start" | "date_end", value: string | null) {
    setDraft((prev) => {
      const next = { ...prev, [key]: value };
      return { ...next, days: buildDays(next.date_start, next.date_end, prev.days) };
    });
  }
  function updateDay(date: string, patch: Partial<TravelDay>) {
    setDraft((prev) => ({
      ...prev,
      days: prev.days.map((day) => day.date === date ? { ...day, ...patch } : day),
    }));
  }
  function addCandidate(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const name = newName.trim();
    if (!name || draft.candidates.length >= MAX_CANDIDATES) return;
    const candidate: Candidate = {
      id: crypto.randomUUID(),
      location: { ...emptyLocation(), name },
      category: newCategory,
      priority: "interested",
      dwell_minutes: null,
      added_via: "manual",
    };
    setDraft((prev) => prev.candidates.length >= MAX_CANDIDATES ? prev : ({
      ...prev,
      candidates: [...prev.candidates, candidate],
    }));
    setNewName("");
  }
  function addSearchedPlace(place: SearchPlace, source: "search" | "ai" | "meal_suggestion" = "search") {
    const id = crypto.randomUUID();
    setDraft((prev) => {
      if (prev.candidates.length >= MAX_CANDIDATES ||
          (source === "meal_suggestion" && (!prev.meal_suggestions || place.category !== "restaurant")) ||
          prev.candidates.some((candidate) => candidate.location.catalog_id === place.catalog_id ||
            (source === "meal_suggestion" && candidate.location.latitude === place.latitude &&
              candidate.location.longitude === place.longitude))) return prev;
      return {
        ...prev,
        candidates: [...prev.candidates, {
          id,
          location: { name: place.name, latitude: place.latitude, longitude: place.longitude, catalog_id: place.catalog_id },
          category: place.category,
          priority: "interested",
          dwell_minutes: null,
          added_via: source,
        }],
      };
    });
  }
  function addMapLocation(location: Location) {
    const candidate: Candidate = {
      id: crypto.randomUUID(), location, category: "other", priority: "interested",
      dwell_minutes: null, added_via: "manual",
    };
    setDraft((prev) => prev.candidates.length >= MAX_CANDIDATES ? prev : ({
      ...prev, candidates: [...prev.candidates, candidate],
    }));
  }
  function updateCandidate(id: string, patch: Partial<Candidate>) {
    setDraft((prev) => ({
      ...prev,
      candidates: prev.candidates.map((candidate) => candidate.id === id ? { ...candidate, ...patch } : candidate),
    }));
  }
  async function checkDraft() {
    setPending(true);
    setError(null);
    setValidation(null);
    try {
      const result = await validateTrip(draft);
      setValidation({ snapshot, result });
    } catch (err) {
      setError({ snapshot, message: err instanceof Error ? err.message : "入力確認に失敗しました。" });
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="space-y-6">
      <TripLibrary draft={draft} onReplace={replaceDraft} onReset={resetDraft} />
      <Panel step="STEP 01" title="どんな旅にしたい？" description="まだ行き先が決まっていなくても大丈夫。分かることから入力できます。">
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="text-sm font-medium">旅行の名前（任意）
            <input className={field} value={draft.title} maxLength={120} placeholder="例：春の関西旅行"
              onChange={(e) => update({ title: e.target.value })} />
          </label>
          <label className="text-sm font-medium">行きたい地域（任意）
            <input className={field} value={draft.region} maxLength={200} placeholder="未定のままでもOK"
              onChange={(e) => update({ region: e.target.value })} />
          </label>
        </div>
        <label className="mt-4 block text-sm font-medium">興味・好み（任意）
          <textarea className={field} value={draft.interests} maxLength={2000} rows={3}
            placeholder="例：自然の景色、地元のごはん、歴史ある街並み"
            onChange={(e) => update({ interests: e.target.value })} />
        </label>
        {process.env.NEXT_PUBLIC_LOCAL_RECOMMENDATIONS === "1" && <AiRecommendations key={JSON.stringify([draft.region, draft.interests])}
          region={draft.region} interests={draft.interests}
          addedIds={draft.candidates.flatMap((candidate) => candidate.location.catalog_id ? [candidate.location.catalog_id] : [])}
          full={draft.candidates.length >= MAX_CANDIDATES}
          onAdd={(place) => addSearchedPlace(place, "ai")} />}
      </Panel>

      <Panel step="STEP 02" title="行きたい場所を集める" description="全部回れるかどうかは、今は考えなくて大丈夫。気になる候補を自由に登録し、行きたい度合いを選んでください。">
        <CandidateMap candidates={draft.candidates} full={draft.candidates.length >= MAX_CANDIDATES} onAdd={addMapLocation} />
        <PlaceSearch key={draft.region} region={draft.region} full={draft.candidates.length >= MAX_CANDIDATES}
          addedIds={draft.candidates.flatMap((candidate) => candidate.location.catalog_id ? [candidate.location.catalog_id] : [])}
          onAdd={addSearchedPlace} />
        <form onSubmit={addCandidate} className="flex flex-col gap-2 sm:flex-row sm:items-end">
          <label className="min-w-0 flex-1 text-sm font-medium">候補地の名前
            <input className={field} value={newName} maxLength={200} required placeholder="観光地・お店など"
              onChange={(e) => setNewName(e.target.value)} />
          </label>
          <label className="text-sm font-medium">カテゴリ
            <select className={field} value={newCategory} onChange={(e) => setNewCategory(e.target.value as Category)}>
              {Object.entries(categoryLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          <button type="submit" className={primary} disabled={!newName.trim() || draft.candidates.length >= MAX_CANDIDATES}>候補に追加</button>
        </form>
        <div className="my-5 grid grid-cols-3 gap-2 text-center">
          {(Object.keys(priorityLabels) as Priority[]).map((key) => (
            <div key={key} className="rounded-lg bg-slate-50 p-3">
              <p className="text-xs text-slate-600">{priorityLabels[key]}</p>
              <p className="mt-1 text-2xl font-bold">{counts[key]}<span className="ml-1 text-xs font-normal">件</span></p>
            </div>
          ))}
        </div>
        {conflicts.size > 0 && <p role="status" className="mb-3 rounded-lg bg-amber-50 p-3 text-sm text-amber-950">同じ施設IDまたは同じ座標の候補があります。現在の計算モデルでは別々に計算できないため、候補を確認してください。入力は自動削除しません。</p>}
        {draft.candidates.length === 0 && <p className="rounded-lg border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">まだ訪問候補がありません。</p>}
        <div className="space-y-3">
          {draft.candidates.map((candidate) => (
            <article key={candidate.id} id={"candidate-" + candidate.id} className="space-y-3 rounded-xl border border-slate-200 p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-emerald-800">{categoryLabels[candidate.category]} · {candidate.added_via === "search" ? "施設検索" : candidate.added_via === "ai" ? "AI推薦" : candidate.added_via === "meal_suggestion" ? "食事提案" : "手動登録"}</span>
                <button className={secondary} type="button" onClick={() => setDraft((prev) => ({
                  ...prev, candidates: prev.candidates.filter((c) => c.id !== candidate.id),
                }))}>削除</button>
              </div>
              {conflicts.get(candidate.id)?.has("catalog") && <p className="text-xs text-amber-900">同じ施設IDの候補があります。</p>}
              {conflicts.get(candidate.id)?.has("coordinates") && <p className="text-xs text-amber-900">同じ座標の候補があります。別施設の可能性もあるため確認してください。</p>}
              {!coordinatesResolved(candidate.location) && <p className="text-xs text-amber-900">位置情報未確定：候補は保持されます。経路計算前に緯度・経度を設定してください。</p>}
              <LocationEditor label="候補地" value={candidate.location}
                onChange={(location) => updateCandidate(candidate.id, { location: location ?? emptyLocation() })} />
              <div className="grid gap-3 sm:grid-cols-3">
                <label className="text-sm font-medium">優先度
                  <select className={field} value={candidate.priority}
                    onChange={(e) => updateCandidate(candidate.id, { priority: e.target.value as Priority })}>
                    {Object.entries(priorityLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                  </select>
                </label>
                <label className="text-sm font-medium">カテゴリ
                  <select className={field} value={candidate.category}
                    onChange={(e) => updateCandidate(candidate.id, { category: e.target.value as Category })}>
                    {Object.entries(categoryLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                  </select>
                </label>
                <label className="text-sm font-medium">希望滞在時間（分）
                  <input type="number" className={field} min={5} max={720} step={1} value={candidate.dwell_minutes ?? ""}
                    placeholder={String(defaultDwell[candidate.category]) + "（目安）"}
                    onChange={(e) => updateCandidate(candidate.id, { dwell_minutes: e.target.value === "" ? null : e.target.valueAsNumber })} />
                </label>
              </div>
              <p className="text-xs text-slate-500">未入力の滞在時間はカテゴリ別の暫定目安を使用します。実際の平均値ではありません。</p>
            </article>
          ))}
        </div>
        <p className="mt-3 text-xs text-slate-500">{draft.candidates.length} / {MAX_CANDIDATES} 件（開発用の暫定上限）</p>
      </Panel>

      <div id="trip-conditions"><Panel step="STEP 03" title="旅行の条件を決める" description="日程や移動手段が決まったら設定します。各日の活動時間と宿泊先を調整できます。">
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="text-sm font-medium">開始日
            <input type="date" className={field} value={draft.date_start ?? ""} onChange={(e) => changeDate("date_start", e.target.value || null)} />
          </label>
          <label className="text-sm font-medium">終了日
            <input type="date" className={field} min={draft.date_start ?? undefined} value={draft.date_end ?? ""} onChange={(e) => changeDate("date_end", e.target.value || null)} />
          </label>
          <label className="text-sm font-medium">移動手段
            <select className={field} value={draft.transport ?? ""} onChange={(e) => update({ transport: e.target.value === "car" ? "car" : e.target.value === "public_transport" ? "public_transport" : null })}>
              <option value="">未定</option><option value="car">自動車</option><option value="public_transport">公共交通機関</option>
            </select>
          </label>
          <label className="flex items-center gap-2 self-end rounded-lg border border-slate-200 px-3 py-3 text-sm">
            <input type="checkbox" checked={draft.meal_suggestions} onChange={(e) => update({ meal_suggestions: e.target.checked })} />
            旅程に合った食事場所も提案してほしい
          </label>
          <LocationEditor label="出発地点" value={draft.start_location} onChange={(location) => update({ start_location: location })} />
          <LocationEditor label="最終到着地点" value={draft.end_location} onChange={(location) => update({ end_location: location })} />
        </div>
        {draft.meal_suggestions && <MealSuggestions key={draft.region} draft={draft}
          onAdd={(place) => addSearchedPlace(place, "meal_suggestion")} />}
        {draft.date_start && draft.date_end && draft.days.length === 0 && (
          <p className="mt-4 text-sm font-medium text-amber-900">旅行期間は1〜{MAX_TRIP_DAYS}日で設定してください（開発用の暫定上限）。</p>
        )}
        {draft.days.length > 0 && (
          <div className="mt-5 space-y-3">
            <h3 className="font-semibold">日別の条件</h3>
            <p className="text-xs text-slate-500">初期値は9:00〜18:00です。日程を変更すると期間外の日別条件はリセットされます。</p>
            {draft.days.map((day, index) => (
              <div key={day.date} className="space-y-3 rounded-xl border border-slate-200 p-4">
                <h4 className="font-semibold">{index + 1}日目 <span className="text-sm font-normal text-slate-500">{day.date}</span></h4>
                <div className="grid gap-3 sm:grid-cols-3">
                  <label className="text-sm font-medium">活動開始
                    <input className={field} type="time" value={day.activity_start ?? ""} onChange={(e) => updateDay(day.date, { activity_start: e.target.value || null })} />
                  </label>
                  <label className="text-sm font-medium">活動終了
                    <input className={field} type="time" value={day.activity_end ?? ""} onChange={(e) => updateDay(day.date, { activity_end: e.target.value || null })} />
                  </label>
                  <label className="text-sm font-medium">移動時間の上限（分）
                    <input className={field} type="number" min={0} max={1440} step={1} placeholder="指定なし"
                      value={day.max_travel_minutes ?? ""} onChange={(e) => updateDay(day.date, { max_travel_minutes: e.target.value === "" ? null : e.target.valueAsNumber })} />
                  </label>
                </div>
                {day.overnight && (
                  <div className="space-y-3">
                    <label className="block text-sm font-medium">この日の宿泊先
                      <select className={field} value={day.overnight.mode}
                        onChange={(e) => updateDay(day.date, { overnight: { mode: e.target.value === "booked" ? "booked" : "undecided", location: null } })}>
                        <option value="undecided">未予約・宿泊エリアの提案を希望</option>
                        <option value="booked">予約済み</option>
                      </select>
                    </label>
                    {day.overnight.mode === "booked" && <LocationEditor label="予約済みの宿泊施設" value={day.overnight.location}
                      onChange={(location) => updateDay(day.date, { overnight: { mode: "booked", location } })} />}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </Panel>

      </div>
      <Panel step="STEP 04" title="入力を確認する" description="経路検索・最適化に必要な条件がそろっているか確認します。実際の旅行プラン生成には別途計算が必要です。">
        <button type="button" className={primary} disabled={pending} onClick={checkDraft}>{pending ? "確認中..." : "旅行条件を確認"}</button>
        {errorMessage && <p role="alert" className="mt-3 rounded-lg bg-red-50 p-3 text-sm text-red-800">{errorMessage}</p>}
        {result && (
          <div role="status" className="mt-4 space-y-3">
            {result.status === "ready_for_route_lookup" ? (
              <p className="rounded-lg bg-emerald-50 p-4 text-sm text-emerald-900">入力条件がそろいました。次は実際の経路検索と最適化による旅程の検証が必要です。</p>
            ) : (
              <div className="rounded-lg bg-amber-50 p-4 text-sm text-amber-950">
                <p className="font-semibold">未確定の条件があります（{result.issues.length}件）</p>
                <ul className="mt-2 list-disc space-y-1 pl-5">
                  {result.issues.map((issue, i) => <li key={issue.path + issue.code + i}>{issue.message}</li>)}
                </ul>
              </div>
            )}
            <p className="text-sm text-slate-600">候補：必須 {result.priority_counts.must}件 ／ 希望 {result.priority_counts.want}件 ／ 興味 {result.priority_counts.interested}件</p>
          </div>
        )}
        <p className="mt-4 text-xs leading-relaxed text-slate-500">入力確認だけでは旅程は生成されません。最適化が有効な場合、マイ旅行で保存後に計算できます。未保存の入力内容は再読み込みするとリセットされます。</p>
        {configuredOptimizationMode !== "disabled" && <a href="#my-trips" className="mt-3 inline-block text-sm text-emerald-800 underline">マイ旅行で保存・最適化する</a>}
      </Panel>
    </div>
  );
}
