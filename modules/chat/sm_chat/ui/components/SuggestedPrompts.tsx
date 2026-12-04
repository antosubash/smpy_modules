/** Starter prompt chips and connected module provider badges. */

import { Badge } from '@simple-module-py/ui/components/ui/badge';
import { Sparkles } from 'lucide-react';

import { keys, useT } from '../utils/i18n';
import type { ChatProviderInfo, ChatSuggestedPrompt } from '../utils/types';

export type SuggestedPromptsProps = {
  providers: ChatProviderInfo[];
  prompts: ChatSuggestedPrompt[];
  disabled?: boolean;
  onSelect: (prompt: string) => void;
};

export function SuggestedPrompts({
  providers,
  prompts,
  disabled = false,
  onSelect,
}: SuggestedPromptsProps) {
  const { t } = useT();

  return (
    <div className="space-y-4" data-testid="chat-suggested-prompts">
      {providers.length > 0 ? (
        <div className="flex flex-wrap justify-center gap-1.5">
          {providers.map((provider) => (
            <Badge key={provider.id} variant="secondary" className="text-xs font-normal">
              {provider.title}
            </Badge>
          ))}
        </div>
      ) : (
        <p className="text-center text-xs text-muted-foreground">
          {t(keys.chat.empty.no_providers)}
        </p>
      )}

      {prompts.length > 0 ? (
        <div className="space-y-2">
          <p className="text-center text-xs font-medium text-muted-foreground">
            {t(keys.chat.prompts.title)}
          </p>
          <div className="flex flex-wrap justify-center gap-2">
            {prompts.map((item) => (
              <button
                key={`${item.provider_id}-${item.id}`}
                type="button"
                disabled={disabled}
                onClick={() => onSelect(item.prompt)}
                className="inline-flex items-center gap-1.5 rounded-full border bg-background px-3 py-1.5 text-xs text-foreground shadow-2xs transition-colors hover:bg-accent hover:text-accent-foreground disabled:pointer-events-none disabled:opacity-50"
              >
                <Sparkles className="size-3 shrink-0 text-primary" aria-hidden="true" />
                <span>{item.label}</span>
              </button>
            ))}
          </div>
        </div>
      ) : (
        <p className="text-center text-xs text-muted-foreground">{t(keys.chat.prompts.empty)}</p>
      )}
    </div>
  );
}
