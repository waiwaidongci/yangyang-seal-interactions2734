"""Input contract for 纸盒封签压合组合."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-seal-interactions'
TITLE = '纸盒封签压合组合'
METHOD = '多项式交叉项'
TEAM = '白岸馆藏装帧车间'
WORKFLOW = '由压合试片记录驻留秒数、含湿量和纸张克重，校验联合项能否解释剥离力。'
DOWNSTREAM = '发布组合强度估计和弱封签复核名单，供包装工艺小试。'
RESOURCE = 'seal-coupons'
SAMPLE_FILE = 'seal-coupon-p02.csv'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    # Cutting the same paper roll into several coupons is not independent evidence.
    # Declaring the roll lets validation hold a whole roll out at a time.  A batch that
    # omits rolls everywhere keeps the legacy coupon-level rule; a partially labelled
    # batch is ambiguous and rejected by normalize().
    roll_id: str | None = Field(default=None, min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    dwell_s: float = Field(ge=0.5, le=12)
    humidity: float = Field(ge=20, le=85)
    stock_gsm: float = Field(ge=50, le=400)
    peel_n: float = Field(ge=0, le=40)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    ridge_alpha: float = Field(0.5, ge=0.01, le=20)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    declared = sum(1 for row in rows if row.get("roll_id"))
    if declared not in (0, len(rows)):
        raise ValueError("Declare roll_id for every observation or for none; a partially "
                         "labelled batch cannot be grouped.")
    return rows
