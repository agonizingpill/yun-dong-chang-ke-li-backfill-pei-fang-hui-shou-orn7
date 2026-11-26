from datetime import datetime
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from domain.rules import GRAM_STEP, ZeroMode

Code = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Z0-9][A-Z0-9-]{2,23}$")]
MachineCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
Weight = Annotated[int, Field(ge=0, le=1000)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Intake(Input):
    code: Code
    donor_surface: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=64)]
    family: Literal["epdm", "tpe"]
    gross_g: Annotated[int, Field(ge=1000, le=500_000)]


class Screen(Input):
    fine_g: Weight
    medium_g: Weight
    coarse_g: Weight
    foreign_g: Weight
    zero_mode: ZeroMode
    machine_code: MachineCode | None = None
    tested_at: datetime | None = None

    @model_validator(mode="before")
    @classmethod
    def _normalize_aliases(cls, data):
        if not isinstance(data, dict):
            return data
        aliases = {
            "machine_code": ("machineCode", "machine_id", "machineId", "machine",
                             "sieve_machine", "sieve_code", "sieve_id"),
            "tested_at": ("testedAt", "test_time", "screened_at", "screen_time",
                          "measured_at", "measurement_time", "recorded_at",
                          "occurred_at", "timestamp"),
        }
        for target, names in aliases.items():
            if data.get(target) == "":
                data[target] = None
            if data.get(target) in (None, ""):
                for name in names:
                    if data.get(name) not in (None, ""):
                        data[target] = data[name]
                        break
            for name in names:
                data.pop(name, None)
        return data


class Preview(Input):
    zone_code: Code
    total_g: Annotated[int, Field(ge=1000, le=60_000, multiple_of=GRAM_STEP)]
    lot_codes: Annotated[list[Code], Field(min_length=1, max_length=2)]


class Reserve(Input):
    code: Code
    token: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]


class Weigh(Input):
    line_code: Annotated[str, StringConstraints(min_length=1, max_length=32)]
    grams: Annotated[int, Field(gt=0, le=60_050, multiple_of=GRAM_STEP)]
