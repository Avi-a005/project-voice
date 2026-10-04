from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import PrincipalDep
from app.providers.catalog import CATALOG
from app.schemas.providers import PriceFieldOut, ProviderFieldOut, ProviderKindOut, ProviderOut
from app.services.credentials import kinds_of
from app.usage.pricing import fields_for

router = APIRouter(prefix="/providers", tags=["providers"])


@router.get("", summary="List supported providers and their capabilities")
async def list_providers(_principal: PrincipalDep) -> list[ProviderOut]:
    return [
        ProviderOut(
            slug=spec.slug,
            name=spec.name,
            description=spec.description,
            docs_url=spec.docs_url,
            fields=[
                ProviderFieldOut(
                    name=f.name,
                    label=f.label,
                    secret=f.secret,
                    required=f.required,
                    input=f.input,
                    placeholder=f.placeholder,
                    help=f.help,
                )
                for f in spec.fields
            ],
            kinds=[
                ProviderKindOut(
                    kind=kind,
                    capabilities=sorted(spec.kinds[kind].capabilities),
                    default_model=spec.kinds[kind].default_model,
                )
                for kind in kinds_of(spec)
            ],
            price_fields=[
                PriceFieldOut(name=f.name, kind=f.kind, label=f.label, unit=f.unit)
                for f in fields_for(kinds_of(spec))
            ],
        )
        for spec in CATALOG.values()
    ]
