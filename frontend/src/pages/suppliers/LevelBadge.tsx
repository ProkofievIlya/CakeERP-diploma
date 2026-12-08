import { Badge } from '../../components/ui';
import { t } from '../../lib/i18n';

const LEVELS: Record<string, ['ok' | 'warn' | 'danger' | undefined, string]> = {
  STABLE: ['ok', 'стабільні'],
  MODERATE: ['warn', 'помірні'],
  VOLATILE: ['danger', 'нестабільні'],
  UNKNOWN: [undefined, 'мало закупівель'],
};

/** How stable a supplier's prices are (coefficient of variation, docs/calc-rules.md §24). */
export function LevelBadge({ level }: { level: string }) {
  const [kind, label] = LEVELS[level] ?? LEVELS.UNKNOWN;
  return <Badge kind={kind}>{t(label)}</Badge>;
}
