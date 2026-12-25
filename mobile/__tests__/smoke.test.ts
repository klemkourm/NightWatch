import { MOBILE_SERVICES_VERSION } from "../src/services";

describe("mobile toolchain smoke test", () => {
  it("exports services version", () => {
    expect(MOBILE_SERVICES_VERSION).toBe("0.1.0");
  });
});
