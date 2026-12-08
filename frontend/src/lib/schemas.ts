import { z } from 'zod';

const decimal = (msg = 'Введіть число') =>
  z
    .string()
    .trim()
    .transform((v) => v.replace(/\s/g, '').replace(',', '.'))
    .refine((v) => v === '' || /^-?\d+(\.\d+)?$/.test(v), msg);

const optionalPositive = decimal().refine((v) => v === '' || Number(v) > 0, 'Має бути більше нуля');

export const loginSchema = z.object({
  username: z.string().trim().min(1, 'Введіть логін'),
  password: z.string().min(1, 'Введіть пароль'),
});
export type LoginForm = z.infer<typeof loginSchema>;

const per100 = decimal().refine((v) => v === '' || (Number(v) >= 0 && Number(v) <= 100), 'Від 0 до 100');

export const ingredientSchema = z
  .object({
    name: z.string().trim().min(2, 'Мінімум 2 символи').max(255),
    kind: z.enum(['RAW', 'PACK']),
    unit: z.enum(['kg', 'g', 'l', 'ml', 'pcs', 'm']),
    unit_mass_g: optionalPositive,
    waste_pct: decimal().refine((v) => v === '' || (Number(v) >= 0 && Number(v) < 100), 'Від 0 до 100'),
    allergens: z.array(z.string()),
    allergens_verified: z.boolean(),
    storage: z.string().max(255),
    protein: per100,
    fat: per100,
    carbs: per100,
    fiber: per100,
    dry_matter_pct: per100,
    sugar_pct: per100,
    sat_fat: per100,
    salt: per100,
    composition: z.string().max(2000),
    label_name: z.string().max(255),
  })
  .refine((d) => d.unit !== 'pcs' || d.unit_mass_g !== '', {
    path: ['unit_mass_g'],
    message: 'Для штучної сировини вкажіть масу 1 шт',
  });
export type IngredientForm = z.input<typeof ingredientSchema>;

const phone = z
  .string()
  .trim()
  .refine((v) => v === '' || /^\+?[0-9 ()-]{7,20}$/.test(v), 'Телефон: цифри, пробіли, дужки, дефіс і «+» на початку');
const email = z
  .string()
  .trim()
  .refine((v) => v === '' || z.email().safeParse(v).success, 'Невірний формат email');
const namePart = z.string().trim().max(150, 'Не більше 150 символів');

/** Own profile: what every user may change about themselves. */
export const profileSchema = z.object({
  last_name: namePart,
  first_name: namePart.min(1, "Вкажіть ім'я"),
  patronymic: namePart,
  email,
  phone,
  position: namePart,
});
export type ProfileForm = z.infer<typeof profileSchema>;

/** Password rules shown before the server checks them (it also rejects common and too similar passwords). */
export const newPassword = z
  .string()
  .min(8, 'Мінімум 8 символів')
  .refine((v) => !/^\d+$/.test(v), 'Пароль не може складатися лише з цифр');

export const passwordSchema = z
  .object({
    old_password: z.string().min(1, 'Введіть поточний пароль'),
    new_password: newPassword,
    repeat: z.string(),
  })
  .refine((v) => v.new_password === v.repeat, { path: ['repeat'], message: 'Паролі не збігаються' });
export type PasswordForm = z.infer<typeof passwordSchema>;

/** A user in the administrator's form; the password is required only for a new user. */
export const userSchema = profileSchema.extend({
  username: z
    .string()
    .trim()
    .min(1, 'Введіть логін')
    .max(150)
    .regex(/^[\w.@+-]+$/, 'Логін: латинські літери, цифри та @ . + - _'),
  role: z.string().min(1),
  is_active: z.boolean(),
  email_notifications: z.boolean(),
  password: z.string(),
});
export type UserForm = z.infer<typeof userSchema>;

/** Rough password strength 0–4 for the hint bar (the server decides). */
export function passwordStrength(p: string): number {
  if (!p) return 0;
  let s = p.length >= 8 ? 1 : 0;
  if (p.length >= 12) s += 1;
  if (/[a-zа-яії]/.test(p) && /[A-ZА-ЯІЇЄҐ]/.test(p)) s += 1;
  if (/\d/.test(p) && /[^\p{L}\d]/u.test(p)) s += 1;
  return s;
}
