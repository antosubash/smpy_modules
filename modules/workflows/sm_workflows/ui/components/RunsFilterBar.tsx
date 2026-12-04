import { Label } from '@simple-module-py/ui/components/ui/label';
import { NativeSelect } from '@simple-module-py/ui/components/ui/native-select';

import { keys, useT } from '../utils/i18n';
import { STATUS_LABEL } from '../utils/labels';
import { RUN_STATUSES, type RunsFilters, type StatusFilter } from '../utils/types';

const OPTIONS: readonly StatusFilter[] = [...RUN_STATUSES, 'stuck'];

interface RunsFilterBarProps {
  filters: RunsFilters;
  definitions: string[];
  onChange: (filters: RunsFilters) => void;
}

export function RunsFilterBar({ filters, definitions, onChange }: RunsFilterBarProps) {
  const { t } = useT();
  const copy = keys.workflows.runs;
  // A filter naming a definition no longer registered still has to show.
  const names =
    filters.name && !definitions.includes(filters.name)
      ? [...definitions, filters.name]
      : definitions;
  return (
    <div className="flex flex-wrap items-end gap-4">
      <div className="space-y-1.5">
        <Label htmlFor="workflows-filter-status">{t(copy.filter_status)}</Label>
        <NativeSelect
          id="workflows-filter-status"
          value={filters.status ?? ''}
          onChange={(e) =>
            onChange({ ...filters, status: (e.target.value || null) as StatusFilter | null })
          }
        >
          <option value="">{t(copy.all_statuses)}</option>
          {OPTIONS.map((status) => (
            <option key={status} value={status}>
              {t(STATUS_LABEL[status])}
            </option>
          ))}
        </NativeSelect>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="workflows-filter-name">{t(copy.filter_name)}</Label>
        <NativeSelect
          id="workflows-filter-name"
          value={filters.name ?? ''}
          onChange={(e) => onChange({ ...filters, name: e.target.value || null })}
          wrapperClassName="min-w-48"
        >
          <option value="">{t(copy.all_definitions)}</option>
          {names.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </NativeSelect>
      </div>
    </div>
  );
}
