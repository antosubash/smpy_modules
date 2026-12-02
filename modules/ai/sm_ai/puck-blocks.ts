/**
 * Loads the optional AI extensions that other modules contribute to this one.
 *
 * Dependency direction: a module that adds AI controls (e.g. newsletter's
 * subject suggestion and digest drafting) knows about `@simple-module-py/ai`,
 * so ai must not know about it. A contributing module ships
 * `<pkg>/ai-extensions.ts`, which imports primitives from `@simple-module-py/ai`
 * and registers its controls; this file globs them in. Because the contributor's
 * file is imported only from *this* one, a host that does not install
 * `simple_module_ai` never builds it — no import of `@simple-module-py/ai` is
 * left dangling, and the host needs no hand-written exclusion.
 *
 * The host imports this file (it matches its `puck-blocks.ts` glob) eagerly at
 * app start, guaranteeing every extension is registered before first render.
 *
 * Two levels up from this directory is the tree holding every installed module
 * package (`modules/` in a workspace checkout, the Python `lib/` dir containing
 * `site-packages/` in a wheel install), so `*` / `*` is `<dist>/<package>` in
 * both. A glob that matches nothing is not an error.
 */
import.meta.glob('../../*/*/ai-extensions.ts', { eager: true });
