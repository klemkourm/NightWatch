/** @type {import('jest').Config} */
module.exports = {
  preset: "jest-expo",
  testMatch: ["**/__tests__/**/*.(test|spec).(ts|tsx)"],
  collectCoverageFrom: [
    "src/services/**/*.{ts,tsx}",
    "!src/services/**/*.d.ts",
  ],
  coverageThreshold: {
    "src/services/": {
      lines: 80,
    },
  },
};
