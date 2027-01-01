/**
 * I18n Validator
 * 国际化验证器，用于检查翻译完整性、使用情况分析和错误检测
 */

import { I18nLoader } from './loader';
import type { ValidationResult, ValidationError, UsageReport, TranslationStats } from './types';

export class I18nValidator {
  private baseLocale: string = 'zh-CN';
  private supportedLocales: string[] = ['zh-CN', 'en-US', 'ru-RU', 'ja-JP'];

  /**
   * 键名白名单。本仓库的命名空间同时使用 camelCase（`charCount`）、
   * snake_case（`qq_credentials_configured`）、kebab-case（`minimax-voice-id`）
   * 和数字前缀（`1day`），因此这里只校验字符集、长度和边界，
   * 不再要求统一的「小驼峰」风格——那会对现有语言包大量误报。
   */
  private static readonly KEY_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_-]*$/;
  private static readonly KEY_MAX_LENGTH = 64;

  /**
   * 验证翻译完整性
   */
  validateCompleteness(localeData: Record<string, any>): ValidationResult {
    const errors: ValidationError[] = [];
    const missingKeys: string[] = [];
    const extraKeys: string[] = [];

    // 获取基准语言数据
    const baseData = localeData[this.baseLocale];
    if (!baseData) {
      errors.push({
        type: 'missing',
        key: this.baseLocale,
        message: `基准语言 ${this.baseLocale} 数据缺失`,
        severity: 'error'
      });
      return { isValid: false, missingKeys, extraKeys, errors };
    }

    // 验证每种语言
    for (const locale of this.supportedLocales) {
      if (locale === this.baseLocale) continue;

      const targetData = localeData[locale];
      if (!targetData) {
        errors.push({
          type: 'missing',
          key: locale,
          message: `语言 ${locale} 数据缺失`,
          severity: 'error'
        });
        continue;
      }

      const result = this.compareWithBaseline(baseData, targetData, locale);
      missingKeys.push(...result.missingKeys);
      extraKeys.push(...result.extraKeys);
      errors.push(...result.errors);
    }

    return {
      isValid: errors.filter(e => e.severity === 'error').length === 0,
      missingKeys,
      extraKeys,
      errors
    };
  }

  /**
   * 对比单个语言包与基准语言包，返回缺失键、多余键和对应错误
   */
  private compareWithBaseline(
    baseData: any,
    targetData: any,
    locale: string
  ): ValidationResult {
    const errors: ValidationError[] = [];

    const baseKeys = this.getAllKeys(baseData);
    const targetKeys = this.getAllKeys(targetData);
    const baseKeySet = new Set(baseKeys);
    const targetKeySet = new Set(targetKeys);

    // 检查缺失的键
    const missing = baseKeys.filter(key => !targetKeySet.has(key));
    missing.forEach(key => {
      errors.push({
        type: 'missing',
        key: `${locale}.${key}`,
        message: `${locale} 中缺失键: ${key}`,
        severity: 'error'
      });
    });

    // 检查多余的键
    const extra = targetKeys.filter(key => !baseKeySet.has(key));
    extra.forEach(key => {
      errors.push({
        type: 'extra',
        key: `${locale}.${key}`,
        message: `${locale} 中存在多余键: ${key}`,
        severity: 'warning'
      });
    });

    return {
      isValid: missing.length === 0,
      missingKeys: missing.map(key => `${locale}.${key}`),
      extraKeys: extra.map(key => `${locale}.${key}`),
      errors
    };
  }

  /**
   * 验证翻译值的有效性
   */
  validateValues(localeData: Record<string, any>): ValidationError[] {
    const errors: ValidationError[] = [];

    for (const [locale, data] of Object.entries(localeData)) {
      this.validateNestedValues(data, locale, '', errors);
    }

    return errors;
  }

  /**
   * 递归验证嵌套值
   */
  private validateNestedValues(
    obj: any,
    locale: string,
    parentKey: string,
    errors: ValidationError[]
  ): void {
    for (const [key, value] of Object.entries(obj)) {
      const fullKey = parentKey ? `${parentKey}.${key}` : key;

      // 数组在本仓库里是叶子节点（例如各 platform 的 `labels` 列表），
      // 逐项校验元素类型，但不把索引当成键名展开。
      if (Array.isArray(value)) {
        value.forEach((item, index) => {
          if (typeof item !== 'string') {
            errors.push({
              type: 'type_mismatch',
              key: `${locale}.${fullKey}[${index}]`,
              message: `数组元素应为字符串，实际为: ${typeof item}`,
              severity: 'error'
            });
          }
        });
        continue;
      }

      if (typeof value === 'object' && value !== null) {
        this.validateNestedValues(value, locale, fullKey, errors);
      } else if (typeof value === 'string') {
        // 检查空值
        if (!value.trim()) {
          errors.push({
            type: 'empty_value',
            key: `${locale}.${fullKey}`,
            message: `空翻译值: ${locale}.${fullKey}`,
            severity: 'warning'
          });
        }

        // 检查插值占位符
        const placeholders = value.match(/\{[^}]+\}/g) || [];
        for (const placeholder of placeholders) {
          if (!/^{[a-zA-Z_][a-zA-Z0-9_]*}$/.test(placeholder)) {
            errors.push({
              type: 'type_mismatch',
              key: `${locale}.${fullKey}`,
              message: `无效的插值占位符: ${placeholder} in ${locale}.${fullKey}`,
              severity: 'warning'
            });
          }
        }
      } else {
        errors.push({
          type: 'type_mismatch',
          key: `${locale}.${fullKey}`,
          message: `翻译值应为字符串，实际为: ${typeof value}`,
          severity: 'error'
        });
      }
    }
  }

  /**
   * 分析翻译使用情况
   */
  validateUsage(translationKeys: string[], usedKeys: string[]): UsageReport {
    const unusedKeys = translationKeys.filter(key => !usedKeys.includes(key));
    const undefinedKeys = usedKeys.filter(key => !translationKeys.includes(key));

    return {
      unusedKeys,
      undefinedKeys,
      coverage: translationKeys.length > 0 ? (usedKeys.length / translationKeys.length) * 100 : 0,
      totalKeys: translationKeys.length,
      usedKeys: usedKeys.length
    };
  }

  /**
   * 生成翻译统计信息
   */
  generateStats(localeData: Record<string, any>): TranslationStats {
    const stats: TranslationStats = {
      modules: {},
      locales: {},
      overall: {
        totalKeys: 0,
        averageCoverage: 0,
        lastSync: new Date().toISOString()
      }
    };

    // 分析每种语言
    for (const [locale, data] of Object.entries(localeData)) {
      const keys = this.getAllKeys(data);
      const translatedKeys = keys.filter(key => {
        const value = this.getValueByKey(data, key);
        return typeof value === 'string' && value.trim() !== '';
      });

      stats.locales[locale] = {
        totalKeys: keys.length,
        translatedKeys: translatedKeys.length,
        coverage: keys.length > 0 ? (translatedKeys.length / keys.length) * 100 : 0
      };

      // 分析模块
      this.analyzeModules(data, locale, stats.modules);
    }

    // 计算总体统计
    const locales = Object.values(stats.locales);
    stats.overall.totalKeys = locales.length > 0 ? Math.max(...locales.map(l => l.totalKeys)) : 0;
    stats.overall.averageCoverage = locales.length > 0
      ? locales.reduce((sum, l) => sum + l.coverage, 0) / locales.length
      : 0;

    return stats;
  }

  /**
   * 分析模块统计
   */
  private analyzeModules(data: any, locale: string, modules: TranslationStats['modules']): void {
    for (const [moduleName, moduleData] of Object.entries(data)) {
      if (typeof moduleData === 'object' && moduleData !== null && !Array.isArray(moduleData)) {
        const moduleKey = `${locale}.${moduleName}`;
        const keys = this.getAllKeys(moduleData);
        const translatedKeys = keys.filter(key => {
          const value = this.getValueByKey(moduleData, key);
          return typeof value === 'string' && value.trim() !== '';
        });

        if (!modules[moduleKey]) {
          modules[moduleKey] = {
            keys: 0,
            coverage: 0,
            lastUpdated: new Date().toISOString()
          };
        }

        modules[moduleKey].keys = keys.length;
        modules[moduleKey].coverage = keys.length > 0
          ? (translatedKeys.length / keys.length) * 100
          : 0;
      }
    }
  }

  /**
   * 获取对象的所有键路径（数组视为叶子节点）
   */
  private getAllKeys(obj: any, prefix: string = ''): string[] {
    const keys: string[] = [];

    for (const [key, value] of Object.entries(obj)) {
      const fullKey = prefix ? `${prefix}.${key}` : key;

      if (typeof value === 'object' && value !== null && !Array.isArray(value)) {
        keys.push(...this.getAllKeys(value, fullKey));
      } else {
        keys.push(fullKey);
      }
    }

    return keys;
  }

  /**
   * 根据键路径获取值
   */
  private getValueByKey(obj: any, keyPath: string): any {
    return keyPath.split('.').reduce((current, key) => {
      return current && current[key];
    }, obj);
  }

  /**
   * 检查插值一致性
   */
  validateInterpolation(localeData: Record<string, any>): ValidationError[] {
    return this.validateInterpolationAgainst(localeData, this.baseLocale, this.supportedLocales);
  }

  /**
   * 以指定基准语言检查插值一致性
   */
  private validateInterpolationAgainst(
    localeData: Record<string, any>,
    baseLocale: string,
    targetLocales: string[]
  ): ValidationError[] {
    const errors: ValidationError[] = [];
    const baseData = localeData[baseLocale];

    if (!baseData) return errors;

    const baseKeys = this.getAllKeys(baseData);

    for (const key of baseKeys) {
      const baseValue = this.getValueByKey(baseData, key);
      if (typeof baseValue !== 'string') continue;

      const basePlaceholders = (baseValue.match(/\{[^}]+\}/g) || []).sort();

      for (const locale of targetLocales) {
        if (locale === baseLocale) continue;

        const targetData = localeData[locale];
        if (!targetData) continue;

        const targetValue = this.getValueByKey(targetData, key);
        if (typeof targetValue !== 'string') continue;

        const targetPlaceholders = (targetValue.match(/\{[^}]+\}/g) || []).sort();

        if (JSON.stringify(basePlaceholders) !== JSON.stringify(targetPlaceholders)) {
          errors.push({
            type: 'type_mismatch',
            key: `${locale}.${key}`,
            message: `插值占位符不匹配: ${locale}.${key}，期望 ${basePlaceholders.join(', ')}，实际 ${targetPlaceholders.join(', ')}`,
            severity: 'error'
          });
        }
      }
    }

    return errors;
  }

  /**
   * 验证键命名规范
   */
  validateKeyNaming(localeData: Record<string, any>): ValidationError[] {
    const errors: ValidationError[] = [];

    for (const [locale, data] of Object.entries(localeData)) {
      this.validateKeyNamingRecursive(data, locale, '', errors);
    }

    return errors;
  }

  /**
   * 递归验证键命名
   */
  private validateKeyNamingRecursive(
    obj: any,
    locale: string,
    parentKey: string,
    errors: ValidationError[]
  ): void {
    for (const key of Object.keys(obj)) {
      const fullKey = parentKey ? `${parentKey}.${key}` : key;

      const problem = this.keyNamingProblem(key);
      if (problem) {
        errors.push({
          type: 'type_mismatch',
          key: `${locale}.${fullKey}`,
          message: `键名不符合命名规范: ${key}（${problem}）`,
          severity: 'warning'
        });
      }

      const value = obj[key];
      if (typeof value === 'object' && value !== null && !Array.isArray(value)) {
        this.validateKeyNamingRecursive(value, locale, fullKey, errors);
      }
    }
  }

  /**
   * 返回键名问题描述，合法时返回 null
   */
  private keyNamingProblem(key: string): string | null {
    if (!key) return '键名为空';
    if (!I18nValidator.KEY_PATTERN.test(key)) {
      return '仅允许字母、数字、下划线和连字符，且必须以字母或数字开头';
    }
    if (key.length > I18nValidator.KEY_MAX_LENGTH) {
      return `长度超过 ${I18nValidator.KEY_MAX_LENGTH} 个字符`;
    }
    if (key.endsWith('_') || key.endsWith('-')) {
      return '不能以下划线或连字符结尾';
    }
    return null;
  }

  /**
   * 从运行时加载器加载一个语言的完整语言包
   */
  private async loadLocaleData(locale: string): Promise<any> {
    try {
      const loader = new I18nLoader();
      return await loader.loadLocale(locale);
    } catch (error) {
      console.error(`加载语言包 ${locale} 时出错:`, error);
      return null;
    }
  }

  /**
   * 验证多个语言包
   *
   * 所有指标都来自真实数据：语言包默认通过 I18nLoader 加载
   * （也可通过第二个参数注入已经加载好的语言包数据）。
   * 基准语言使用 `this.baseLocale`（缺失时退化为第一个成功加载的语言）。
   */
  async validateLocales(
    locales: string[] = this.supportedLocales,
    localeData?: Record<string, any>
  ): Promise<{
    summary: {
      totalLocales: number;
      totalKeys: number;
      missingKeys: number;
      emptyValues: number;
      invalidInterpolations: number;
      completeness: number;
    };
    details: ValidationResult[];
    recommendations: string[];
  }> {
    const loaded: Record<string, any> = {};
    const loadErrors = new Map<string, ValidationResult>();

    const isUsable = (data: any): boolean =>
      !!data && typeof data === 'object' && !Array.isArray(data) && Object.keys(data).length > 0;

    for (const locale of locales) {
      let data: any;
      try {
        // 显式传入数据时以传入值为准，不再回落到加载器
        data = localeData ? localeData[locale] : await this.loadLocaleData(locale);
      } catch (error) {
        data = null;
        console.error(`验证语言包 ${locale} 时出错:`, error);
      }

      if (!isUsable(data)) {
        loadErrors.set(locale, {
          isValid: false,
          missingKeys: [],
          extraKeys: [],
          errors: [
            {
              type: 'missing',
              key: locale,
              message: `无法加载语言包 ${locale}：未取得任何翻译数据`,
              severity: 'error'
            }
          ]
        });
        continue;
      }

      loaded[locale] = data;
    }

    const loadedLocales = locales.filter(locale => loaded[locale]);

    // 基准语言：优先 zh-CN，缺失时退化为第一个成功加载的语言
    const baselineLocale = loaded[this.baseLocale] ? this.baseLocale : loadedLocales[0];
    const baseData = baselineLocale ? loaded[baselineLocale] : undefined;
    const baseKeys = baseData ? this.getAllKeys(baseData) : [];

    const details: ValidationResult[] = [];
    let missingKeys = 0;
    let comparedLocales = 0;

    for (const locale of locales) {
      const loadError = loadErrors.get(locale);
      if (loadError) {
        details.push(loadError);
        continue;
      }
      if (!baseData || locale === baselineLocale) {
        details.push({ isValid: true, missingKeys: [], extraKeys: [], errors: [] });
        continue;
      }

      const result = this.compareWithBaseline(baseData, loaded[locale], locale);
      details.push(result);
      missingKeys += result.missingKeys.length;
      comparedLocales += 1;
    }

    // 空值与插值错误也只统计真实检查结果
    const emptyValues = this.validateValues(loaded)
      .filter(error => error.type === 'empty_value')
      .length;
    const invalidInterpolations = baseData
      ? this.validateInterpolationAgainst(loaded, baselineLocale, loadedLocales).length
      : 0;

    // 完整性 = (基准语言键数 × 成功加载的语言数 - 缺失键数) / 全部键位；
    // 基准语言与自身相比视为完整，因此只有基准语言可用时为 100。
    const totalSlots = baseKeys.length * loadedLocales.length;
    const completeness = totalSlots > 0 ? ((totalSlots - missingKeys) / totalSlots) * 100 : 0;
    const totalKeys = baseKeys.length;

    const recommendations: string[] = [];
    if (loadErrors.size > 0) {
      recommendations.push(`以下语言包无法加载，请检查模块路径或构建产物: ${[...loadErrors.keys()].join(', ')}`);
    }
    if (!baseData) {
      recommendations.push('没有可用的基准语言包，无法判断键完整性');
    } else if (comparedLocales === 0) {
      recommendations.push(`只有基准语言 ${baselineLocale} 可用，缺少可对比的其他语言包`);
    }
    if (missingKeys > 0) {
      recommendations.push(`有 ${missingKeys} 个键在部分语言中缺失，请优先补齐核心模块`);
    }
    if (emptyValues > 0) {
      recommendations.push(`有 ${emptyValues} 个空翻译值，请补充实际文案`);
    }
    if (invalidInterpolations > 0) {
      recommendations.push(`有 ${invalidInterpolations} 处插值占位符与基准语言不一致`);
    }
    if (recommendations.length === 0) {
      recommendations.push('所有语言包键集合一致、无空值，插值占位符与基准语言一致');
    }
    recommendations.push('源码中 t()/tm() 的键使用情况由 `node scripts/check-i18n-keys.mjs` 单独校验');

    return {
      summary: {
        totalLocales: loadedLocales.length,
        totalKeys,
        missingKeys,
        emptyValues,
        invalidInterpolations,
        completeness
      },
      details,
      recommendations
    };
  }

  /**
   * 生成验证报告
   */
  generateReport(localeData: Record<string, any>, usedKeys: string[] = []): {
    completeness: ValidationResult;
    values: ValidationError[];
    interpolation: ValidationError[];
    naming: ValidationError[];
    usage: UsageReport | null;
    stats: TranslationStats;
  } {
    const completeness = this.validateCompleteness(localeData);
    const values = this.validateValues(localeData);
    const interpolation = this.validateInterpolation(localeData);
    const naming = this.validateKeyNaming(localeData);
    const stats = this.generateStats(localeData);

    let usage: UsageReport | null = null;
    if (usedKeys.length > 0) {
      const allKeys = this.getAllKeys(localeData[this.baseLocale] || {});
      usage = this.validateUsage(allKeys, usedKeys);
    }

    return {
      completeness,
      values,
      interpolation,
      naming,
      usage,
      stats
    };
  }
}
