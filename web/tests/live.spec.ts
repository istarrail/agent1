import { test, expect } from "@playwright/test";
const fixture = {
  email: process.env.TRACORD_LIVE_EMAIL || "",
  password: process.env.TRACORD_LIVE_PASSWORD || "",
};
test.skip(
  !fixture.email || !fixture.password,
  "Set TRACORD_LIVE_EMAIL and TRACORD_LIVE_PASSWORD to run live tests",
);

test("real backend supports the complete web CRUD flow", async ({ page }) => {
  const failedRequests: string[] = [];
  const apiErrors: string[] = [];
  page.on("requestfailed", (request) => {
    // 此用例验证后端业务链路；第三方底图失败单独记录，页面跳转取消静态请求属正常行为。
    if (request.url().includes("/api/"))
      failedRequests.push(
        `${request.method()} ${request.url()} ${request.failure()?.errorText}`,
      );
  });
  page.on("response", (response) => {
    if (response.url().includes("/api/") && response.status() >= 400)
      apiErrors.push(
        `${response.status()} ${response.request().method()} ${response.url()}`,
      );
  });

  await page.goto("/login");
  await page.getByLabel("邮箱地址").fill(fixture.email);
  await page.getByLabel("密码", { exact: true }).fill(fixture.password);
  await page.getByRole("button", { name: "登录并出发" }).click();
  await expect(page).toHaveURL(/\/map$/);
  await expect(
    page.getByText("已点亮城市").locator("..").getByText("00"),
  ).toBeVisible();

  await page.getByRole("button", { name: "点亮这座城市", exact: true }).click();
  await expect(page.getByRole("button", { name: "取消点亮", exact: true })).toBeVisible();
  await expect(page.getByText("已点亮城市").locator("..").getByText("01")).toBeVisible();
  await page.getByRole("button", { name: "取消点亮", exact: true }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(page.getByRole("button", { name: "点亮这座城市", exact: true })).toBeVisible();
  await expect(page.getByText("已点亮城市").locator("..").getByText("00")).toBeVisible();

  await page.getByRole("link", { name: "旅行手账" }).click();
  await page.getByRole("button", { name: "新建旅行" }).click();
  await page.getByLabel("选择城市", { exact: true }).fill("杭州");
  await page.getByRole("button", { name: "创建旅行记录" }).click();
  await expect(
    page.getByRole("link", { name: /杭州 · 第 \d+ 次旅程/ }),
  ).toBeVisible();
  await page.getByRole("link", { name: /杭州 · 第 \d+ 次旅程/ }).click();

  await page.getByRole("button", { name: "记一笔", exact: true }).click();
  await page.getByLabel("金额（元）").fill("88.50");
  await page.getByLabel("分类", { exact: true }).selectOption("2");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.getByRole("cell", { name: "¥88.50" })).toBeVisible();
  const editBill = page.getByRole("button", { name: /修改账单/ });
  await editBill.click();
  await page.getByLabel("金额（元）").fill("99");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.getByRole("cell", { name: "¥99.00" })).toBeVisible();

  await page.getByRole("button", { name: "写笔记", exact: true }).click();
  await page.getByLabel("旅行笔记").fill("真实后端联调笔记");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.getByText("真实后端联调笔记")).toBeVisible();

  await page.getByRole("link", { name: "行程与预算" }).click();
  await page.getByRole("button", { name: "写计划", exact: true }).click();
  await page.getByLabel("选择城市", { exact: true }).fill("杭州");
  await page.getByLabel("旅行计划").fill("真实后端联调计划");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.getByText("真实后端联调计划")).toBeVisible();
  await page.getByRole("button", { name: "设预算", exact: true }).click();
  await page.getByLabel("选择城市", { exact: true }).fill("杭州");
  await page.getByLabel("分类", { exact: true }).selectOption("2");
  await page.getByLabel("预算金额（元）").fill("500");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.getByText("剩余预算 ¥401.00")).toBeVisible();

  await page.goto("/trips");
  await page.getByRole("link", { name: /杭州 · 第 \d+ 次旅程/ }).click();
  await page.getByRole("button", { name: /删除笔记/ }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await page.getByRole("button", { name: "清空账单" }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await page.getByRole("button", { name: "删除旅行", exact: true }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(page).toHaveURL(/\/trips$/);

  await page.goto("/plans");
  await page.getByRole("button", { name: "删除杭州计划" }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await page.getByRole("button", { name: /删除预算/ }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(
    page.getByRole("heading", { name: "把向往，变成一份计划" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "给旅途留一点余量" }),
  ).toBeVisible();

  expect(apiErrors).toEqual([]);
  expect(failedRequests).toEqual([]);
});

test("real AI endpoint returns a user-visible response", async ({ page }) => {
  test.skip(
    process.env.TRACORD_TEST_AI !== "1",
    "AI live test is opt-in because it can be slow and uses model resources",
  );
  test.setTimeout(210000);
  await page.goto("/login");
  await page.getByLabel("邮箱地址").fill(fixture.email);
  await page.getByLabel("密码", { exact: true }).fill(fixture.password);
  await page.getByRole("button", { name: "登录并出发" }).click();
  await expect(page).toHaveURL(/\/map$/);
  await page.goto("/assistant");
  await page
    .getByLabel("发送给旅行助手的消息")
    .fill("你好，请只回复一句简短问候，不要执行任何操作。");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText("正在理解你的旅行想法…")).toBeHidden({
    timeout: 180000,
  });
  const reply = page.locator(".message.assistant .message-bubble").last();
  await expect(reply).not.toBeEmpty();
  await expect(reply).not.toContainText("连接失败");
  await expect(reply).not.toContainText("等待超时");
});

test("saved draft returns a bounded itinerary and rejects an impossible budget", async ({ page }) => {
  const city = process.env.TRACORD_PLAN_CITY;
  const attraction = process.env.TRACORD_PLAN_ATTRACTION;
  test.skip(!city || !attraction, "Seed a planning case for the dedicated live account");
  test.setTimeout(380000);

  await page.goto("/login");
  await page.getByLabel("邮箱地址").fill(fixture.email);
  await page.getByLabel("密码", { exact: true }).fill(fixture.password);
  await page.getByRole("button", { name: "登录并出发" }).click();
  await expect(page).toHaveURL(/\/map$/);

  const draft = async () => {
    await page.goto("/plans?city=" + encodeURIComponent(city!));
    await page.getByRole("button", { name: "让 AI 帮我规划" }).click();
    await expect(page).toHaveURL(/\/assistant$/);
    const input = page.getByLabel("发送给旅行助手的消息");
    await expect(input).toHaveValue(/^请帮我规划/);
    return input;
  };

  let input = await draft();
  const query = await input.inputValue();
  const budget = Number(query.match(/^总预算：([\d.]+) 元$/m)?.[1]);
  expect(budget).toBeGreaterThan(0);
  expect(query).toContain("必去景点：" + attraction);
  await page.getByRole("button", { name: "发送", exact: true }).click();
  const reply = page.locator(".message.assistant .message-bubble").last();
  await expect(reply.getByRole("heading", { name: attraction!, exact: true })).toBeVisible({
    timeout: 180000,
  });
  const text = await reply.locator(".itinerary-summary").innerText();
  const renderedCost = Number(text.match(/¥([\d,.]+)/)?.[1].replaceAll(",", ""));
  expect(renderedCost).toBeLessThanOrEqual(budget);

  input = await draft();
  await input.fill(query.replace(/^总预算：.*$/m, "总预算：0.01 元"));
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(reply).toContainText("没有找到符合预算", { timeout: 180000 });
  await page.getByRole("button", { name: "编辑上一份规划草稿" }).click();
  await expect(input).toHaveValue(/总预算：0\.01 元/);
});
