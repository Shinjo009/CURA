# CURA API documentation

Source of truth: the FastAPI application at `main` commit `b2d7c38`. These files describe that build. They do not change it.

| File | Contents |
| --- | --- |
| [CURA_API_Reference.md](CURA_API_Reference.md) | Every registered route, auth, errors, streaming, Explore My Health |
| [CURA_Integration_Guide.md](CURA_Integration_Guide.md) | How SuperShyft web, mobile, and QA should call those routes |
| [openapi.json](openapi.json) | OpenAPI exported from `app.openapi()`. Full request and response schemas |
| [postman_collection.json](postman_collection.json) | One request per supported method, including `GET /metrics` |
| [examples/](examples/) | Sanitized bodies. Not live member data |

`openapi.json` lists 31 operations. `GET /metrics` is registered with `include_in_schema=False`, so the Postman collection has 32 requests. That matches the 32-route inventory.

The preliminary notes in Downloads were drafts. Where they said "verify", this set uses the implemented models.
