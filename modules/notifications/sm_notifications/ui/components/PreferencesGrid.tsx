/** The email mode and a row per notification kind with a checkbox per channel. */

import { keys, type Translate, useT } from '../utils/i18n';
import type { Channel, EmailMode, KindPreference, Preferences } from '../utils/types';

const CHANNELS: Channel[] = ['in_app', 'email'];
const MODES: EmailMode[] = ['immediate', 'daily', 'off'];
const HINT_ID = 'notifications-email-needs-in-app';

function kindLabel(t: Translate, kind: KindPreference): string {
  if (kind.label_key) {
    const translated = t(kind.label_key);
    if (translated && translated !== kind.label_key) return translated;
  }
  return kind.label || kind.key;
}

interface Props {
  value: Preferences;
  onMode: (mode: EmailMode) => void;
  onToggle: (kind: string, channel: Channel, on: boolean) => void;
}

export function PreferencesGrid({ value, onMode, onToggle }: Props) {
  const { t } = useT();
  const copy = keys.notifications.preferences;
  const modeLabel: Record<EmailMode, string> = {
    immediate: t(copy.mode_immediate),
    daily: t(copy.mode_daily),
    off: t(copy.mode_off),
  };
  const channelLabel: Record<Channel, string> = {
    in_app: t(copy.channel_in_app),
    email: t(copy.channel_email),
  };
  const emailOff = !value.email_available;
  // notify() writes nothing for a kind that is off in the app, so its email cannot be on.
  const anyInAppOff = value.kinds.some((kind) => !kind.channels.in_app);
  return (
    <div className="space-y-6">
      <fieldset className="space-y-2" disabled={emailOff}>
        <legend className="text-sm font-medium">{t(copy.email_mode)}</legend>
        {MODES.map((mode) => (
          <label key={mode} className="flex items-center gap-2 text-sm">
            <input
              type="radio"
              name="email_mode"
              value={mode}
              checked={value.email_mode === mode}
              disabled={emailOff}
              onChange={() => onMode(mode)}
            />
            {modeLabel[mode]}
          </label>
        ))}
        {emailOff && <p className="text-sm text-muted-foreground">{t(copy.email_unavailable)}</p>}
      </fieldset>
      <table className="w-full text-sm">
        <caption className="sr-only">{t(copy.kinds)}</caption>
        <thead>
          <tr className="border-b text-left">
            <th className="py-2 font-medium">{t(copy.kind)}</th>
            {CHANNELS.map((channel) => (
              <th key={channel} className="py-2 font-medium">
                {channelLabel[channel]}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {value.kinds.map((kind) => {
            const label = kindLabel(t, kind);
            return (
              <tr key={kind.key} className="border-b">
                <td className="py-2">{label}</td>
                {CHANNELS.map((channel) => {
                  const needsInApp = channel === 'email' && !kind.channels.in_app;
                  return (
                    <td key={channel} className="py-2">
                      <input
                        type="checkbox"
                        data-kind={kind.key}
                        data-channel={channel}
                        aria-label={`${label}: ${channelLabel[channel]}`}
                        aria-describedby={needsInApp ? HINT_ID : undefined}
                        checked={kind.channels[channel] && !needsInApp}
                        disabled={needsInApp}
                        onChange={(event) => onToggle(kind.key, channel, event.target.checked)}
                      />
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
      {anyInAppOff && (
        <p id={HINT_ID} className="text-sm text-muted-foreground">
          {t(copy.email_needs_in_app)}
        </p>
      )}
    </div>
  );
}
