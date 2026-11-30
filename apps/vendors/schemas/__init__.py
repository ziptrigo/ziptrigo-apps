"""Pydantic/ninja schemas for the shared vendors JWT API (`/api/vendors/`)."""

from .vendor import (
    MAX_MERGE_IDS,
    VendorsActivitySchema,
    VendorsAliasCreateSchema,
    VendorsAliasSchema,
    VendorsConflictSchema,
    VendorsCurrencyTotalSchema,
    VendorsListSchema,
    VendorsLookupSchema,
    VendorsMergeSchema,
    VendorsRefSchema,
    VendorsUpdateSchema,
    VendorsUsageSchema,
    VendorsVendorDetailSchema,
    VendorsVendorSchema,
)

__all__ = [
    'MAX_MERGE_IDS',
    'VendorsActivitySchema',
    'VendorsAliasCreateSchema',
    'VendorsAliasSchema',
    'VendorsConflictSchema',
    'VendorsCurrencyTotalSchema',
    'VendorsListSchema',
    'VendorsLookupSchema',
    'VendorsMergeSchema',
    'VendorsRefSchema',
    'VendorsUpdateSchema',
    'VendorsUsageSchema',
    'VendorsVendorDetailSchema',
    'VendorsVendorSchema',
]
