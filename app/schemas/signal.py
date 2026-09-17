from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class SignalIn(BaseModel):
    signal_id: str = Field(min_length=1, max_length=128)
    exchange: Literal["okx", "bitget"]
    inst_id: str = Field(min_length=1, max_length=64, alias="instId")
    market: Literal["spot", "swap"]
    side: Literal["buy", "sell"]
    ord_type: Literal["limit", "market", "post_only", "ioc", "fok"] = Field(alias="ordType")
    px: Decimal | None = None
    sz: Decimal = Field(gt=0)
    reduce_only: bool | None = Field(default=None, alias="reduceOnly")
    pos_side: Literal["long", "short", "net"] | None = Field(default=None, alias="posSide")
    time_in_force: str | None = Field(default=None, alias="timeInForce")

    model_config = {"populate_by_name": True, "extra": "allow"}

    @field_validator("px", "sz", mode="before")
    @classmethod
    def reject_float(cls, v):
        if isinstance(v, float):
            raise ValueError("float not allowed for px/sz; use string or int")
        return v

    @model_validator(mode="after")
    def check_price(self):
        if self.ord_type in ("limit", "post_only") and (self.px is None or self.px <= 0):
            raise ValueError("px required and must be > 0 for limit/post_only orders")
        return self


class SignalOut(BaseModel):
    signal_id: str
    status: str
