from datetime import datetime

from sqlalchemy import Integer, String, UniqueConstraint, Text, DateTime
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class CompanyCards(Base):
    __tablename__ = "company_cards"

    __table_args__ = (
        UniqueConstraint(
            "url",
            "address",
            name="uq_company_cards_url_address_run_tag",
        ),
    )

    company_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    own_domain: Mapped[str | None] = mapped_column(String(255))
    address: Mapped[str] = mapped_column(Text, nullable=False)
    city: Mapped[str] = mapped_column(String(100))
    schedule: Mapped[str | None] = mapped_column(Text)  
    services: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    scraped_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
