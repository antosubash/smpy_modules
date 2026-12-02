/**
 * Loads the AI UI extensions that other modules contribute to the host when
 * `@simple-module-py/ai` is installed.
 *
 * Dependency direction: a module that adds AI-assisted controls (such as
 * pagebuilder's media alt-text suggestions) knows about `@simple-module-py/ai`,
 * so `ai` must not know about it. A contributing module ships
 * `<pkg>/ai-extensions.ts`, which imports primitives from
 * `@simple-module-py/ai` and registers its controls into its own local
 * registry; this file globs them in. Because the contributor's file is
 * imported only from *this* one, a host that does not install `ai` never
 * builds it — no import of `@simple-module-py/ai` is left dangling, and the
 * host needs no hand-written exclusion.
 *
 * The host imports this file (it matches its `puck-blocks.ts` glob) eagerly at
 * app start, which is what guarantees every AI extension is registered before
 * the first render.
 */
import.meta.glob('../../*/*/ai-extensions.ts', { eager: true });
