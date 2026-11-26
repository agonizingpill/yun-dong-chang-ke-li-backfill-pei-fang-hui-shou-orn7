from fastapi import APIRouter, Body, Depends

from core.auth import actor, allow
from core.roles import WRITE
from domain import drift

router = APIRouter()


@router.get("/sieve/drift")
def drift_overview(machine_code: str | None = None, user=Depends(actor)):
    return drift.overview(machine_code)


@router.get("/sieve/machines")
def machines(user=Depends(actor)):
    return drift.overview()


@router.post("/sieve/machines", status_code=201)
def create_machine(payload: dict, user=Depends(actor)):
    allow(user, WRITE)
    return drift.create_machine(payload, user)


@router.get("/sieve/machines/{machine_code}")
def machine_detail(machine_code: str, user=Depends(actor)):
    return drift.overview(machine_code)


for _path in (
    "/sieve/machines/{machine_code}/standards",
    "/sieve/machines/{machine_code}/standard",
    "/sieve/machines/{machine_code}/samples",
    "/sieve/machines/{machine_code}/readings",
    "/sieve/machine/{machine_code}/standards",
    "/sieve/machine/{machine_code}/standard",
    "/sieve/sieves/{machine_code}/standards",
    "/sieve/{machine_code}/standards",
    "/sieve/{machine_code}/standard",
):
    def _standard_route(machine_code: str, payload: dict = Body(...), user=Depends(actor)):
        allow(user, WRITE)
        return drift.record_standard(payload, user, machine_code)

    router.add_api_route(_path, _standard_route, methods=["POST"], status_code=201)

    def _list_route(machine_code: str, user=Depends(actor)):
        return drift.overview(machine_code)

    router.add_api_route(_path, _list_route, methods=["GET"])


for _path in ("/sieve/standards", "/sieve/standard", "/sieve/samples", "/sieve/calibration-samples"):
    def _generic_standard(payload: dict = Body(...), user=Depends(actor)):
        allow(user, WRITE)
        return drift.record_standard(payload, user)

    router.add_api_route(_path, _generic_standard, methods=["POST"], status_code=201)

    def _generic_list(user=Depends(actor)):
        return drift.overview()

    router.add_api_route(_path, _generic_list, methods=["GET"])


for _path in (
    "/sieve/machines/{machine_code}/calibrate",
    "/sieve/machines/{machine_code}/calibration",
    "/sieve/machines/{machine_code}/reset",
    "/sieve/{machine_code}/calibrate",
    "/sieve/{machine_code}/calibration",
):
    def _calibrate_route(machine_code: str, payload: dict | None = Body(default=None), user=Depends(actor)):
        allow(user, WRITE)
        return drift.record_calibration(payload or {}, user, machine_code)

    router.add_api_route(_path, _calibrate_route, methods=["POST"], status_code=201)


for _path in ("/sieve/calibrate", "/sieve/calibrations", "/sieve/reset"):
    def _generic_calibrate(payload: dict | None = Body(default=None), user=Depends(actor)):
        allow(user, WRITE)
        return drift.record_calibration(payload or {}, user)

    router.add_api_route(_path, _generic_calibrate, methods=["POST"], status_code=201)


for _path in (
    "/sieve/rejudge", "/sieve/reassess", "/sieve/judge",
):
    def _rejudge(payload: dict | None = Body(default=None), user=Depends(actor)):
        allow(user, WRITE)
        return drift.rejudge(payload or {}, user)

    router.add_api_route(_path, _rejudge, methods=["POST"], status_code=200)


for _path in (
    "/sieve/machines/{machine_code}/rejudge",
    "/sieve/machines/{machine_code}/reassess",
    "/sieve/machines/{machine_code}/judge",
):
    def _machine_rejudge(machine_code: str, payload: dict | None = Body(default=None), user=Depends(actor)):
        allow(user, WRITE)
        body = dict(payload or {})
        body.setdefault("machine_code", machine_code)
        return drift.rejudge(body, user)

    router.add_api_route(_path, _machine_rejudge, methods=["POST"], status_code=200)


@router.post("/sieve/cusum")
def cusum_calculation(payload: dict, user=Depends(actor)):
    from domain.cusum import CUSUM_BINS, cusum_series

    errors = payload.get("errors", payload.get("error_g"))
    allowance = payload.get("allowance_g", payload.get("allowance", 2))
    limit = payload.get("trip_limit_g", payload.get("threshold_g", payload.get("limit", 10)))
    if isinstance(errors, dict):
        return {bin_name: cusum_series(errors.get(bin_name, []), allowance, limit) for bin_name in CUSUM_BINS}
    if isinstance(errors, list):
        return cusum_series(errors, allowance, limit)
    normalized = drift.normalize_standard(payload)
    return {
        bin_name: cusum_series([normalized[f"{bin_name}_error_g"]], allowance, limit)
        for bin_name in CUSUM_BINS
    }


@router.get("/sieve/outages")
def outages(user=Depends(actor)):
    data = drift.overview()
    return {"outages": data["outages"], "shifts": data["shifts"]}


@router.get("/sieve/affected")
def affected(user=Depends(actor)):
    data = drift.overview()
    return {"lots": data["held_lots"], "lot_codes": data["affected_lot_codes"], "recalls": data["recalls"]}


@router.get("/sieve/holds")
def holds(user=Depends(actor)):
    return affected(user)


@router.get("/sieve/recalls")
@router.get("/sieve/recall")
def sieve_recalls(user=Depends(actor)):
    return drift.overview()["recalls"]


@router.get("/weigh/recalls")
@router.get("/weigh/recall")
def weigh_recalls(user=Depends(actor)):
    return drift.overview()["recalls"]


@router.get("/recalls")
@router.get("/recall")
def all_recalls(user=Depends(actor)):
    return drift.overview()["recalls"]
