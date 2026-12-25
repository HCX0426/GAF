/**
 * 模型候选列表的合并规则 (TD-440).
 *
 * 网关目录说的是「网关现在报了什么」，用户配置说的是「我要用什么」。两者不是
 * 同一件事：手填过的模型名、临时换过的上游，都只存在于后者。刷新目录时如果整段
 * 替换，用户会以为配置被清了（DB 里其实还在，只是界面上选不回去）。
 *
 * 所以一律取并集，且目录项在前 —— 目录是「最新已知的可用集合」，手填项跟在后面。
 */

/** 合并网关目录与已有配置项，去重保序（目录在前，已有项补在后面）。 */
export function mergeModelList(catalogIds: readonly string[], saved: unknown): string[] {
  const catalog = catalogIds.map((m) => String(m).trim()).filter(Boolean);
  const savedList = Array.isArray(saved) ? saved.map((m) => String(m).trim()).filter(Boolean) : [];
  return Array.from(new Set([...catalog, ...savedList]));
}

/**
 * 当前默认模型若不在目录里，需要单独补一行下拉项，并标成「自定义」。
 * 返回 null 表示目录已覆盖当前值，无需补。
 */
export function customModelOption(
  catalogIds: readonly string[],
  current: unknown,
): { value: string; label: string; custom: true } | null {
  const id = typeof current === 'string' ? current.trim() : '';
  if (!id) return null;
  if (catalogIds.some((m) => String(m).trim() === id)) return null;
  return { value: id, label: id, custom: true };
}
