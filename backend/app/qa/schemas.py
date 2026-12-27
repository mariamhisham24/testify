from pydantic import BaseModel, Field


class ChecksConfig(BaseModel):
    mobile: bool = True
    rtl: bool = True
    network_flakes: bool = True
    ux_clarity: bool = True
    load_test: bool = False
    load_vus: int = Field(default=50, ge=5, le=1000)


class ScanCreateRequest(BaseModel):
    target_url: str = Field(min_length=7, max_length=2048)
    mode: str = Field(default="safe_live", pattern="^(safe_live|full_chaos)$")
    checks: ChecksConfig = Field(default_factory=ChecksConfig)


class StrategistStep(BaseModel):
    persona: str
    selector: str | None = None
    action: str
    description: str


class StrategistPlan(BaseModel):
    target_url: str
    focus_areas: list[str]
    steps: list[StrategistStep]


class CandidateBug(BaseModel):
    persona: str
    bug_key: str
    title: str
    severity: str = "medium"
    category: str = "functional"
    viewport: str = "1440px"
    repro_steps: list[str]
    evidence_note: str
    screenshot_path: str | None = None
    bbox: tuple[int, int, int, int] | None = None
    bbox_label: str | None = None
    playwright_script: str | None = None
