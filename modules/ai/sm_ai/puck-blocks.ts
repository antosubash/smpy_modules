/**
 * Loads the AI UI extensions that other modules contribute when `@simple-module-py/ai`
 * is installed.
 *
 * Dependency direction: a consuming module (pagebuilder, news) wants to mount
 * optional AI controls without adding a static import of `@simple-module-py/ai`
 * to its standalone bundle. It ships `<pkg>/ai-extensions.ts`, which imports
 * primitives from `@simple-module-py/ai` and registers its UI into its own
 * zero-AI-import slot registry. This file globs those extension entrypoints in.
 *
 * The host imports this file (it matches its `puck-blocks.ts` glob) eagerly at
 * app start, so a host that does not install `simple_module_ai` never builds
 * any `ai-extensions.ts` file and never tries to resolve `@simple-module-py/ai`.
 */
import.meta.glob('../../*/*/ai-extensions.ts', { eager: true });
