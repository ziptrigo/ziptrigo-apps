"""Vendors: matching what an app read to a user's own vendor, and everything the user can do with
the vendor list (rename, vet, merge, delete).

**Matching** (`match_vendor`, run when a receipt is processed) is deterministic. Every name a vendor
is known by is stored as an alias under a normalized key (`normalize_key`: casefolded, accents and
punctuation gone, `&` read as "and", legal forms like LLC or GmbH dropped), and a key belongs to at
most one vendor per user. For a name the AI read, in the order of the issue:

1. a vetted vendor: the key is one of its aliases (or, failing that, its name is the name read),
   else a near match on a vetted vendor's keys;
2. an unvetted vendor: the key is one of its aliases or its name is the name read (exact only, so
   the pipeline never builds on its own guesses);
3. otherwise a new, unvetted vendor named as the AI read it.

The key is looked up first and the exact name only when nobody holds the key; when they point at two
different vendors (a backfill leaves a vendor without the alias for its own name when another group
claimed the key first) the vetted one wins, and the key's holder when both or neither are.

**Teaching** is what makes the next receipt land on the right vendor: moving a receipt to another
vendor (Receipts' `assign_vendor`) points the alias for the name the AI read on it at the chosen
vendor, a rename keeps the old name as an alias, and a merge moves the merged vendors' aliases. The
one key teaching never takes is a vetted vendor's own name (`Staples` keeps `staples` however many
receipts read "Staples" are moved elsewhere), so what the vendors list says and what matching does
can't disagree; `teaches_extracted_name` says which case a receipt is in. Nothing here touches an
app's existing rows except a rename or a merge, through the hooks of `apps.vendors.registry`.

**Lock order**: vendor rows first (`FOR NO KEY UPDATE`, in id order), then each app's own rows;
`drop_if_orphan` takes the vendor with `SKIP LOCKED`. See `editing`.

Callers pass objects they already fetched *for the requesting user* (a missing or foreign id is the
caller's 404); like the products' services, these functions raise Django's `ValidationError` for
bad input.
"""

from .aliases import (
    ensure_alias,
    is_own_name_key,
    point_alias,
    teaches_extracted_name,
    vendor_for_key,
)
from .editing import (
    MAX_ALIASES_PER_VENDOR,
    OWN_NAME_MESSAGE,
    add_alias,
    delete_vendor,
    drop_if_orphan,
    lock_vendor,
    merge_vendors,
    remove_alias,
    rename_vendor,
    set_vetted,
)
from .errors import AliasTaken, VendorNameTaken
from .listing import (
    SUGGESTION_LIMIT,
    VENDOR_STATUSES,
    filter_by_name,
    list_vendors,
    suggest_vendors,
    vendor_counts,
    with_alias_names,
)
from .matching import (
    MIN_NEAR_LENGTH,
    NEAR_RATIO,
    create_with_alias,
    find_vendor,
    lookup_vendor,
    match_vendor,
    vet_vendor,
)
from .names import LEGAL_FORMS, check_name, clean_name, normalize_key

__all__ = [
    'MAX_ALIASES_PER_VENDOR',
    'OWN_NAME_MESSAGE',
    'AliasTaken',
    'add_alias',
    'remove_alias',
    'LEGAL_FORMS',
    'MIN_NEAR_LENGTH',
    'NEAR_RATIO',
    'SUGGESTION_LIMIT',
    'VENDOR_STATUSES',
    'VendorNameTaken',
    'check_name',
    'clean_name',
    'create_with_alias',
    'delete_vendor',
    'drop_if_orphan',
    'ensure_alias',
    'filter_by_name',
    'find_vendor',
    'is_own_name_key',
    'list_vendors',
    'lock_vendor',
    'lookup_vendor',
    'match_vendor',
    'merge_vendors',
    'normalize_key',
    'point_alias',
    'rename_vendor',
    'set_vetted',
    'suggest_vendors',
    'teaches_extracted_name',
    'vendor_counts',
    'vendor_for_key',
    'vet_vendor',
    'with_alias_names',
]
