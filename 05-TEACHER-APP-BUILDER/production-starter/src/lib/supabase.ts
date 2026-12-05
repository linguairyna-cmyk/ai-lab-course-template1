import { createClient, type SupabaseClient } from "@supabase/supabase-js";

const url = import.meta.env.VITE_SUPABASE_URL as string | undefined;
const anonKey = import.meta.env.VITE_SUPABASE_ANON_KEY as string | undefined;

/** Без змінних середовища застосунок працює в демо-режимі з тестовими даними в пам'яті. */
export const supabase: SupabaseClient | null = url && anonKey ? createClient(url, anonKey) : null;
export const isDemo = supabase === null;
