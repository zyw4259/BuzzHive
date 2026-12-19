import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import globals from "globals";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist", "src/api/schema.d.ts"] },
  js.configs.recommended,
  ...tseslint.configs.strictTypeChecked,
  reactHooks.configs.flat.recommended,
  {
    languageOptions: {
      globals: globals.browser,
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
    rules: {
      // 模板字符串里直接放数字很常见，也没有歧义
      "@typescript-eslint/restrict-template-expressions": ["error", { allowNumber: true }],
      // 路由库用 throw redirect() / throw notFound() 表达跳转
      "@typescript-eslint/only-throw-error": "off",
    },
  },
  {
    files: ["src/{api,lib,ui}/**/*.{ts,tsx}"],
    rules: {
      "no-restricted-imports": ["error", {
        patterns: [{
          group: ["@/features/**", "@/pages/**", "@/router", "**/features/**", "**/pages/**", "**/router"],
          message: "公共请求、规则和 UI 不应依赖具体页面，所需数据通过参数传入。",
        }],
      }],
    },
  },
  {
    files: ["*.config.{js,ts}"],
    languageOptions: { globals: globals.node },
    ...tseslint.configs.disableTypeChecked,
  },
);
