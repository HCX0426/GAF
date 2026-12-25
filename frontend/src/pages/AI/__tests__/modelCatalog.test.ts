/**
 * TD-440: 模型目录只描述「网关现在报了什么」，不能覆盖用户已选项。
 * 这两条把合并/补行规则钉住 —— 前端渲染路径测不到的地方，逻辑在这里测。
 */
import { describe, it, expect } from 'vitest';
import { customModelOption, mergeModelList } from '@/pages/AI/modelCatalog';

describe('mergeModelList', () => {
  it('目录项在前，用户手填项保留在后面', () => {
    expect(mergeModelList(['a', 'b'], ['my-custom'])).toEqual(['a', 'b', 'my-custom']);
  });

  it('两边都有的项只留一份，目录的位置不变', () => {
    expect(mergeModelList(['a', 'b'], ['b', 'c'])).toEqual(['a', 'b', 'c']);
  });

  it('空值、空串、非数组一律当空处理', () => {
    expect(mergeModelList(['a'], undefined)).toEqual(['a']);
    expect(mergeModelList(['a'], 'a,b')).toEqual(['a']);
    expect(mergeModelList(['a'], ['', '  ', 'b'])).toEqual(['a', 'b']);
    expect(mergeModelList([], ['x'])).toEqual(['x']);
  });
});

describe('customModelOption', () => {
  it('当前值不在目录里时补一行', () => {
    expect(customModelOption(['a', 'b'], 'mine')).toEqual({ value: 'mine', label: 'mine', custom: true });
  });

  it('当前值在目录里时不补', () => {
    expect(customModelOption(['a', 'b'], 'a')).toBeNull();
  });

  it('没有当前值时不补', () => {
    expect(customModelOption(['a'], '')).toBeNull();
    expect(customModelOption(['a'], undefined)).toBeNull();
  });
});
