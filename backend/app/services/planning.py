from datetime import timedelta

from app.domain.planning import (
    DEFAULT_DWELL_MINUTES,
    MAX_TRIP_DAYS,
    DraftValidation,
    EffectiveCandidate,
    Location,
    PriorityCounts,
    ReadinessIssue,
    TripDraft,
)


def validate_draft(draft: TripDraft) -> DraftValidation:
    """Check input readiness, not route feasibility or optimality."""
    issues: list[ReadinessIssue] = []

    def issue(code: str, path: str, message: str) -> None:
        issues.append(ReadinessIssue(code=code, path=path, message=message))

    def check_location(location: Location | None, path: str, label: str) -> None:
        if location is None:
            issue("location_missing", path, f"{label}を設定してください。")
        elif location.latitude is None or location.longitude is None:
            issue(
                "coordinates_unresolved",
                path,
                f"{label}（{location.name}）の位置情報が未確定です。",
            )

    if draft.date_start is None or draft.date_end is None:
        issue("dates_missing", "dates", "旅行の開始日と終了日を設定してください。")
    else:
        count = (draft.date_end - draft.date_start).days + 1
        if count < 1 or count > MAX_TRIP_DAYS:
            issue("date_range_invalid", "dates", f"旅行期間は1〜{MAX_TRIP_DAYS}日です。")
        else:
            expected = [draft.date_start + timedelta(days=i) for i in range(count)]
            if [day.date for day in draft.days] != expected:
                issue("days_mismatch", "days", "旅行期間に対応する日別条件を設定してください。")

    if draft.transport is None:
        issue("transport_missing", "transport", "移動手段を選んでください。")
    check_location(draft.start_location, "start_location", "出発地点")
    check_location(draft.end_location, "end_location", "最終到着地点")

    for index, day in enumerate(draft.days):
        path = f"days.{index}"
        if (
            day.activity_start is None
            or day.activity_end is None
            or day.activity_start >= day.activity_end
        ):
            issue(
                "activity_window_invalid",
                path,
                f"{day.date}の活動開始・終了時刻を設定してください（開始より終了が後）。",
            )
        if draft.date_end is not None and day.date < draft.date_end:
            if day.overnight is None:
                issue("lodging_missing", path, f"{day.date}の宿泊条件を設定してください。")
            elif day.overnight.mode == "booked":
                check_location(day.overnight.location, f"{path}.overnight", "予約済み宿泊先")
        elif day.overnight is not None:
            issue("unexpected_overnight", path, "最終日には宿泊条件を設定しないでください。")

    if not draft.candidates:
        issue("candidates_missing", "candidates", "訪問候補を1件以上追加してください。")
    for candidate in draft.candidates:
        check_location(candidate.location, f"candidates.{candidate.id}", "訪問候補")

    return DraftValidation(
        status="needs_input" if issues else "ready_for_route_lookup",
        issues=issues,
        priority_counts=PriorityCounts(
            must=sum(candidate.priority == "must" for candidate in draft.candidates),
            want=sum(candidate.priority == "want" for candidate in draft.candidates),
            interested=sum(
                candidate.priority == "interested" for candidate in draft.candidates
            ),
        ),
        effective_candidates=[
            EffectiveCandidate(
                id=candidate.id,
                dwell_minutes=(
                    candidate.dwell_minutes
                    if candidate.dwell_minutes is not None
                    else DEFAULT_DWELL_MINUTES[candidate.category]
                ),
                dwell_source="user" if candidate.dwell_minutes is not None else "category_default",
            )
            for candidate in draft.candidates
        ],
    )
