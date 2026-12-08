// API types. Models come from the generated OpenAPI schema (schema.d.ts, `make api-types`):
// a backend change that breaks the frontend shows up in `tsc`, not at runtime.
// Computed responses (cost, requirements, dictionaries) are described by hand below.
import type { components } from './schema';

/** A component of the OpenAPI schema by name (a response; `XxxRequest` for input). */
export type Schema<K extends keyof components['schemas']> = components['schemas'][K];

export type Me = Schema<'Me'>;
export type Ingredient = Schema<'Ingredient'>;
export type Recipe = Schema<'Recipe'>;
export type Notification = Schema<'Notification'>;
export type User = Schema<'User'>;
export type Price = Schema<'Price'>;

export interface Page<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export interface CostLine {
  index: number;
  type: 'RAW' | 'SEMI' | 'PACK';
  name: string;
  ref_id: number | null;
  qty: string;
  unit: string;
  gross_g: string | null;
  net_g: string | null;
  waste_pct: string;
  cost: string | null;
  /** purchase price of the ingredient per `price_unit` (null for a semi or without prices) */
  price: string | null;
  price_unit: string;
  share: string | null;
  issues: string[];
}

/** A sale price of one 1C price type on the recipe card (calc §28). */
export interface SalePriceRow {
  price_type: string;
  date: string;
  /** as in 1C, per `unit` */
  price: string;
  /** pcs | kg; empty — per unit of the calculation */
  unit: string;
  vat_included: boolean;
  /** without VAT, per unit of the calculation; null — the piece mass is unknown */
  basis_price: string | null;
  margin_amount: string | null;
  margin_pct: string | null;
  /** the main price: the costing margin comes from it */
  main: boolean;
}

export interface Cost {
  recipe: number;
  name: string;
  complete: boolean;
  approximate: boolean;
  sum_net_g: string;
  yield_g: string;
  cooking_loss_pct: string | null;
  material_cost: string | null;
  packaging_cost: string | null;
  cost_per_kg: string | null;
  pricing: Record<string, string | null>;
  /** sale prices from 1C by price type with the margin of each (roles without prices get []) */
  sale_prices: SalePriceRow[];
  nutrition100: Record<string, string>;
  nutrition_complete: boolean;
  /** dry matter, moisture, fat and sugar on dry matter per 100 g; null — not every raw material has dry matter */
  solids: Record<
    'dry_pct' | 'moisture_pct' | 'fat_pct' | 'sugar_pct' | 'fat_on_dry_pct' | 'sugar_on_dry_pct',
    string | null
  > | null;
  allergens: string[];
  may_contain: string[];
  /** raw materials whose allergens the technologist has not confirmed: an empty `allergens` is then unknown */
  allergens_unverified: string[];
  issues: Array<{ code: string; text: string }>;
  lines: CostLine[];
}

export interface Need {
  ingredient: number;
  name: string;
  gross_kg: string;
  pcs: string;
  /** in the stock unit (eggs in pieces); null when the unit mass is unknown */
  qty: string | null;
  unit: string | null;
}

export interface Dictionaries {
  allergens: Record<string, string>;
  units: Record<string, string>;
  item_kinds: Record<string, string>;
  /** role code → name, in the order of the permission matrix */
  roles: Record<string, string>;
}

/** GET /api/counters/ (a plain async Django view, not in the OpenAPI schema). */
export interface Counters {
  unread: number;
  /** raw materials without any price / without nutrition facts */
  no_price: number;
  no_nutrition: number;
  /** only for roles that approve recipe versions */
  pending_versions?: number;
}

/** GET /api/analytics/changes/ rows (analytics database report, not in the OpenAPI schema). */
type Num = string | null;
export interface PriceChange {
  ingredient_id: number;
  ingredient: string;
  /** purchase unit the prices are per */
  unit: string;
  first_price: string;
  last_price: string;
  first_date: string;
  last_date: string;
  changes: number;
  change_pct: Num;
}
export interface CostChange {
  recipe_id: number;
  recipe: string;
  kind: string;
  first_cost: Num;
  last_cost: Num;
  complete: number;
  change_pct: Num;
}
