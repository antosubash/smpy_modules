# AI user guide

The AI settings page is for platform administrators. It appears as **AI** in
the admin sidebar's **System** group for users with the `admin` role. The
page lives at `/admin/ai/`. The page and its API both require the `ai.manage`
permission.

The page is titled **AI**, with the description "Connection settings for the
chat and embedding providers every module shares." It shows four model-slot
cards (**Chat**, **Fast**, **Vision**, **Embeddings**), **Agent guardrails**,
**Network**, and one **Save** button below them. The page configures shared
connections and upper-bound agent limits; domain agents and prompts are defined
by the modules that register them.

## The four slots

| Card | Description on the page | Required? |
|---|---|---|
| **Chat** | Primary model modules use for text generation and agents. | Yes. Modules that generate text fail until it works. |
| **Fast** | Optional lower-latency/cheaper chat tier. | No. Falls back to **Chat** when **Not configured**. |
| **Vision** | Optional multimodal chat tier for image attachments. | No. Falls back to **Chat** when **Not configured**. |
| **Embeddings** | Optional endpoint for vector embeddings. | No. Starts as **Not configured**; used by search/retrieval modules. |

The slots are separate so deployments can route fast classification, vision,
primary chat, and embeddings to different models or endpoints (for example,
separate vLLM processes on one GPU host).

## Fields

Both cards have the same fields. **Embeddings** adds **Vector dimension**.

| Field | What it means |
|---|---|
| **Provider** | Who serves the model. Chat offers `anthropic`, `openai`, `google` and `openai_compatible`. Embeddings offers `openai`, `google` and `openai_compatible`, plus **Not configured**. Anthropic has no embeddings API, so it isn't offered there. |
| **Model** | The model name exactly as the provider spells it, *without* a provider prefix: `claude-opus-5`, not `anthropic:claude-opus-5`. The placeholder says "model name, no provider prefix". Chat's model can't be saved blank. |
| **Base URL** | Labelled **Base URL (required)** when the provider is `openai_compatible`, with the placeholder `http://your-server:8000/v1`: point it at the server's `/v1` URL. For other providers it is **Base URL (optional override)** (placeholder "provider default"). Leave it blank unless you route through a proxy or gateway. |
| **API key** | The provider's key. The field never shows a stored key. Its placeholder says **saved — leave blank to keep** when a key is stored, or **not set** when none is. For `openai_compatible` the key may stay empty (vLLM, Ollama and LM Studio usually don't check it). |
| **Vector dimension** (Embeddings only) | The width of the vectors the embedding model produces, e.g. `1536`. The page reminds you: "Vector stores fix collection width to this — changing it means re-indexing." `0` means not set. |

### `openai_compatible`

Use this provider for any server that speaks the OpenAI API: vLLM, Ollama, LM
Studio, or a self-hosted gateway. It needs a **Base URL**. If you leave the
**API key** empty, the module sends a placeholder key, because the OpenAI
protocol requires one.

### An unknown provider

A provider written outside this page (with `scripts/set_setting.py`) can hold
a value that isn't in the list,
for example a typo. The select then shows it as "`<value>` (unknown provider)",
and every save fails until you pick a real provider.

## Keeping, replacing and clearing a key

- **Keep it:** leave **API key** blank. The stored key is untouched.
- **Replace it:** type the new key and **Save**. Leading and trailing spaces
  are trimmed (a key copied with a trailing newline would otherwise fail at
  the provider).
- **Remove it:** click **Clear** next to the field (shown only while a key is
  stored). The button turns into **Will clear**, the field is disabled, and the
  key is deleted on **Save**. Click **Will clear** again to cancel.

Keys are encrypted before they are stored, and the page and API never send a
stored key back. They only report whether one is set.

## Saving

**Save** writes both cards at once. On success the page shows "AI settings
saved" and reloads the values from the server. On failure it shows "Save
failed: …" with the reason, e.g. `chat_provider: Value error, chat_provider
must be one of …`.

A save applies at once to the server process that handled it. On a deployment
with several worker processes, see [operations.md](operations.md#multiple-workers).

## Test connection

Each card has a **Test connection** button. It makes one small real call
through that slot's *saved* settings. Chat sends the prompt "Reply with the
single word: ok"; Embeddings embeds the same text.

- While a card has unsaved edits, its button is disabled and the card says
  "Save your changes first — the test runs against saved settings."
- Success shows **OK — `<model>` (`<n>` ms)**.
- Failure says in red what kind of failure it was: the slot is not fully
  configured, the key can no longer be decrypted, the base URL was refused
  (see [Private endpoints](#private-endpoints)), the endpoint could not be
  reached or refused the connection, it refused the key, it answered with an
  error status, or it did not answer in time. The provider's own message is
  not shown; it is in the server log. A failed test is a result, not an
  error page.
- Saving clears earlier test results, since they described the old
  configuration.

Run **Test connection** after every change. The modules that use AI only
discover a bad key or URL when they make their own call.

## Load models

Beside **Test connection**, **Load models** asks the slot's *saved* endpoint
which models it serves and offers them as suggestions in the **Model** field.
The field stays free text, so a model the server does not list (an alias) can
still be typed.

- Like the test, the button is disabled while the card has unsaved edits.
- Success shows **Models found: `<n>` — pick one in the Model field**; above
  500 models it shows the first 500 alphabetically and says so.
- Failure shows the error in red, the same way a failed test does.
- Changing the provider, URL or key clears the suggestions, since they
  described the old endpoint.

## Private endpoints

A base URL receives the slot's API key, so by default it must resolve to
public addresses only: saving one that points at `localhost`, a private
network (`10.x`, `192.168.x`, a container name on the same network), a
link-local address or the cloud metadata service fails with "this URL points
at a private or local address". To use a local endpoint such as Ollama, vLLM
on the same host, or a gateway inside your network, tick **Allow private base
URLs** on the **Network** card and save. Changing it needs the
`settings.edit` permission as well as `ai.manage`; without it the box is shown
read-only.

## "The stored key … cannot be decrypted"

This message, in a test result or from a module, means the server's
`SM_SECRET_KEY` changed after the key was saved, and the old key is not in
`SM_SECRET_KEY_PREVIOUS`. Type the key again and **Save**. See [operations.md](operations.md#secret-key-rotation).
