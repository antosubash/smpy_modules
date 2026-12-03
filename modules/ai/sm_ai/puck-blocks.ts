/**
 * Loads the optional AI UI extensions that other modules contribute.
 *
 * Dependency direction: a consuming module (such as analytics' report summary)
 * knows about `@simple-module-py/ai`, so `sm_ai` must not know about it. A
 * contributing module ships `<pkg>/ai-extensions.ts`, which imports its own
 * registry hook and registers its AI-powered UI; this file globs them in.
 * Because the contributor's file is imported only from *this* one, a host that
 * does not install `simple_module_ai` never builds it — no import of
 * `@simple-module-py/ai` is left dangling, and the host needs no hand-written
 * exclusion.
 *
 * The host imports this file (it matches its `puck-blocks.ts` glob) eagerly at
 * app start, which guarantees every AI extension is registered before the first
 * render.
 *
 * Two levels up from this directory is the tree that holds every installed
 * module package (`modules/` in a workspace checkout, the Python `lib/` dir
 * that contains `site-packages/` in a wheel install), so `*` / `*` is
 * `<dist>/<package>` in both. A glob that matches nothing is not an error.
 */
import.meta.glob('../../*/*/ai-extensions.ts', { eager: true });
