from pydantic import BaseModel, Field


class ImportanceRatingResponse(BaseModel):
    rating: int = Field(description="Importance integer from 1 to 10")

    @property
    def clamped(self) -> int:
        return min(10, max(1, self.rating))
