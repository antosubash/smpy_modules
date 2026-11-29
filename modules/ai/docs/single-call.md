# Slot status and one metered call

Import these contracts from `sm_ai.contracts` (available in 0.0.17).
Consumers own prompts, output types, temperature and image privacy checks.

## Check configuration cheaply

```python
from sm_ai.contracts import AiStatus, status

slots: AiStatus = status()  # {"chat": True, "embedding": False}
```

The flags validate provider, model, required key and base URL locally. Keys
are decrypted only for validation and never returned. Missing or unreadable
keys make a slot false. OpenAI-compatible endpoints can have no key. URL
syntax and private IP literals are checked; no DNS, provider construction or
network call occurs. Embedding dimensions remain a separate `embedding_dim()`
contract. This is a configuration hint, not a quota or connectivity check.

`AiModule` registers a shared-prop provider: signed-in Inertia pages receive
`props.ai` with that exact shape. Anonymous and scoped API-token principals
receive no `ai` prop, and their page renders never read the AI configuration.
The web holder follows settings hot reload; headless callers use the existing
worker settings cache.

```tsx
const { ai } = usePage<{ ai?: { chat: boolean; embedding: boolean } }>().props;
const canSummarise = ai?.chat === true;
```

## Make one call in a request

```python
from sm_ai.contracts import RequiresAiRequest, call

@router.post("/summarise")
async def summarise(charge=RequiresAiRequest()):
    result = await call("Summarise this text: ...", str, request_charge=charge)
    return {"text": result.output, "model": result.model_name}
```

Pass the dependency's result, including `None` when billing is absent or not
running. The helper does not charge again. `RequiresAiRequest` owns billing's
subject selection (tenant or user), `Idempotency-Key` header, 402
`quota_exceeded`, and 409 replay/conflict/spent-key responses. Let a raised
`AiCallError` escape the handler, or re-raise an HTTP exception, to refund the
charge. Returning an error response keeps it. Do not attach another
`RequiresAiRequest` dependency or call `consume_requests` for the same call.

## Make one call in a worker

```python
from pydantic import BaseModel
from pydantic_ai import BinaryContent
from sm_ai.contracts import AiCallError, call

class Count(BaseModel):
    count: int

try:
    result = await call(
        "Count the trees.", Count,
        images=[BinaryContent(data=safe_picture, media_type="image/jpeg")],
        temperature=0.0,
        tenant_id=billing_subject,
        idempotency_key=attempt_key,
        source="my_module:count",
        session_factory=session_factory,
    )
except AiCallError as exc:
    record_failure(exc.code)
else:
    save_count(result.output.count, result.model_name)
```

Workers must pass a nonempty billing subject (`tenant_id`), idempotency key
and source. With billing installed, `consume_requests` charges one
`ai.requests` before execution; refusal never invokes the provider. Without
billing it is admitted. Installed but broken billing fails closed and its
exception propagates. Worker charges are retained on provider failure.

Keys deduplicate billing only. A repeated worker key can still execute a
provider call: claim execution separately. Images keeps its once-per-lease
claim and display-copy privacy gate; neither belongs in this helper. Never
put personal data in a key or source.

## Result, errors and limits

`call(instruction, output_type, *, images=(), temperature=None, model=None,
tenant_id=None, idempotency_key=None, source=None, session_factory=None,
request_charge=...)` returns `AiCallResult[T]`: `output: T` and
`model_name: str`. `output_type` can be `str` or a Pydantic model class.
Structured output stays a typed model; serialization and aliases belong to
the consumer. Images carry the consumer's explicit MIME type.

Exactly one metering mode is required: worker fields or `request_charge`.
Invalid combinations raise `ValueError`. The helper resolves with
`max_retries=0`, uses an Agent with `retries=0`, and caps the run at one
provider request. It has no tools, streaming or automatic retry. A consumer
that must resolve before claiming execution may supply `model`, which must
come from `resolve_model(max_retries=0)`.

`AiCallError` subclasses `AiError`; its `code: AiFailureCode` is one of:

| Code | Meaning |
| --- | --- |
| `ai_not_configured` | Connection resolution failed, before worker metering |
| `quota_exceeded` | Worker metering refused the call |
| `invalid_output` | The provider response failed output validation |
| `ai_error` | The provider call failed for another reason |

Messages contain only the stable code; provider details are available as
`__cause__` for server diagnostics. Cancellation, worker time limits and unexpected consumer errors propagate unchanged. HTTP
quota errors occur in the dependency before the handler and keep billing's
usual envelope.
