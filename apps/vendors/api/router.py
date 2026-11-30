"""The shared `Router` instance for `/api/vendors/`. Every endpoint module (`vendors.py`,
`finding.py`) registers onto this one object, the same shape as the products' routers.

Authentication is set once, here, for the whole router (JWT; `JWTAuth` also rejects a user who is
not `ACTIVE`), so an endpoint can't be added without it.
"""

from ninja import Router

from apps.accounts.auth import JWTAuth

router = Router(tags=['Vendors'], auth=JWTAuth())
