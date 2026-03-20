from pydantic import BaseModel, Field, validator
from typing import Optional
from datetime import date
from decimal import Decimal


class FundGuardRecord(BaseModel):
    fund_id:            str            = Field(..., description="Unique fund identifier")
    fund_name:          str
    isin:               Optional[str]  = Field(None, pattern=r"^[A-Z]{2}[A-Z0-9]{10}$")
    nav:                Decimal        = Field(..., gt=0, description="Net asset value")
    nav_date:           date
    currency:           str            = Field(..., min_length=3, max_length=3)
    shares_outstanding: Optional[Decimal] = Field(None, gt=0)
    asset_class:        str
    domicile:           Optional[str]
    manager_name:       Optional[str]

    @validator("currency")
    def currency_upper(cls, v):
        return v.upper()

    @validator("nav", pre=True)
    def parse_nav(cls, v):
        if isinstance(v, str):
            v = v.replace("$", "").replace(",", "").strip()
        return v

    @validator("nav_date", pre=True)
    def parse_date(cls, v):
        if isinstance(v, str):
            for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y%m%d"):
                try:
                    from datetime import datetime
                    return datetime.strptime(v, fmt).date()
                except ValueError:
                    continue
        return v


class FundGuardBatch(BaseModel):
    records:          list[FundGuardRecord]
    source_file:      str
    processed_at:     str
    confidence_score: float = Field(..., ge=0.0, le=1.0)
