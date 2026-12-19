import { test, expect, type Page } from "@playwright/test";

const user = { id: 42, username: "旅行者", email: "test@example.com" };
const session = { user, access_token: "access", refresh_token: "refresh" };
const plan = {
  days: 1,
  people: 2,
  total_cost: 85,
  itinerary: [
    {
      day: 1,
      activities: [
        {
          type: "attraction",
          position: "西湖",
          start_time: "09:00",
          cost: 0,
          transports: [{ mode: "metro", start_time: "08:30", cost: 5 }],
        },
        {
          type: "lunch",
          position: "湖边面馆",
          start_time: "12:00",
          cost: 80,
          transports: [],
        },
      ],
    },
  ],
};

test.afterEach(async ({ page }) => {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth + 1,
  );
  expect(overflow, "页面不应产生横向溢出").toBe(false);
});

async function setup(page: Page, loggedIn = true) {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  let trips = [{ id: 1, adcode: "330100", create_time: "2026-11-01T10:00:00" }];
  let bills = [
    {
      id: 1,
      amount: "80.00",
      category: 2,
      custom_category: null as string | null,
    },
  ];
  let notes = [{ id: 1, trip_id: 1, content: "西湖边的秋天很好看。" }];
  let plans = [
    {
      id: 1,
      adcode: "330100",
      content: "去西湖看日落",
      update_time: "2026-11-01T10:00:00",
    },
  ];
  let budgets = [
    {
      id: 1,
      adcode: "330100",
      category: 2,
      amount: "500.00",
      custom_category: null as string | null,
      update_time: "2026-11-01T10:00:00",
    },
  ];
  let lighted = ["330100"];
  const calls: {
    path: string;
    method: string;
    body: any;
    auth: string | undefined;
  }[] = [];
  if (loggedIn)
    await page.addInitScript(
      (value) =>
        localStorage.setItem("tracord.web.session.v1", JSON.stringify(value)),
      session,
    );
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace("/api", "");
    const method = request.method();
    const body = request.postDataJSON();
    calls.push({ path, method, body, auth: request.headers().authorization });
    let data: unknown = { result: "success" };
    if (path === "/user/login" || path === "/user/register") data = session;
    else if (path === "/user/refresh-token") data = { access_token: "renewed" };
    else if (path === "/user/map/key") data = { key: "" };
    else if (path === "/bills/categories")
      data = {
        1: "交通",
        2: "餐饮",
        3: "购物",
        4: "住宿",
        5: "娱乐",
        6: "其他",
      };
    else if (path === "/cities/lighted") data = { adcode: lighted };
    else if (path === "/cities/light") {
      lighted.push(body.adcode);
      trips.push({
        id: trips.length + 1,
        adcode: body.adcode,
        create_time: "2026-11-12T10:00:00",
      });
    } else if (path.startsWith("/cities/") && method === "DELETE")
      lighted = lighted.filter((code) => code !== path.split("/").pop());
    else if (path === "/trips") data = { trips };
    else if (path === "/trips/add")
      trips.push({
        id: trips.length + 1,
        adcode: body.adcode,
        create_time: "2026-11-12T10:00:00",
      });
    else if (/^\/trips\/\d+$/.test(path)) {
      if (method === "DELETE")
        trips = trips.filter((t) => t.id !== Number(path.split("/").pop()));
      else data = trips.find((t) => t.id === Number(path.split("/").pop()));
    } else if (/^\/bills\/trip\//.test(path)) {
      if (method === "DELETE") bills = [];
      else data = { bills };
    } else if (path === "/bills/add")
      bills.push({ ...body, id: Math.max(0, ...bills.map((b) => b.id)) + 1 });
    else if (/^\/bills\/\d+$/.test(path)) {
      const id = Number(path.split("/").pop());
      if (method === "DELETE") bills = bills.filter((b) => b.id !== id);
      if (method === "PUT")
        bills = bills.map((b) => (b.id === id ? { ...b, ...body } : b));
    } else if (path.startsWith("/notes/trip/")) data = { notes };
    else if (path === "/notes/add")
      notes.push({ ...body, id: notes.length + 2 });
    else if (path.startsWith("/notes/") && method === "DELETE")
      notes = notes.filter((n) => n.id !== Number(path.split("/").pop()));
    else if (/^\/plans\/\d+\/ai-draft$/.test(path)) {
      const code = path.split("/")[2];
      if (code !== "330100") return route.fulfill({ status: 404, json: { detail: "请先保存这座城市的计划或预算" } });
      data = { query: "请帮我规划去杭州的旅行行程。\n目的地：杭州\n总预算：500.00 元\n分类预算参考：餐饮 500.00 元\n已有计划：\n去西湖看日落", truncated: false };
    }
    else if (path === "/plans") data = plans;
    else if (path === "/plans/set") {
      const existing = plans.find((p) => p.adcode === body.adcode);
      if (existing) existing.content = body.content;
      else
        plans.push({
          ...body,
          id: plans.length + 1,
          update_time: "2026-11-12T10:00:00",
        });
    } else if (path.startsWith("/plans/") && method === "DELETE")
      plans = plans.filter((p) => p.id !== Number(path.split("/").pop()));
    else if (path === "/budget") data = { budgets };
    else if (path === "/budget/set") {
      const existing = budgets.find(
        (b) => b.adcode === body.adcode && b.category === body.category,
      );
      if (existing) Object.assign(existing, body);
      else
        budgets.push({
          ...body,
          id: budgets.length + 1,
          update_time: "2026-11-12T10:00:00",
        });
    } else if (path.startsWith("/budget/") && method === "DELETE")
      budgets = budgets.filter((b) => b.id !== Number(path.split("/").pop()));
    else if (path === "/agent/chat")
      return route.fulfill({
        contentType: "text/plain; charset=utf-8",
        body: `为你安排好了。⟦PLAN⟧${JSON.stringify(plan)}⟦/PLAN⟧祝旅途愉快！`,
      });
    else if (path !== "/user/verify-code")
      throw new Error(`Unmocked API: ${method} ${path}`);
    await route.fulfill({ json: data });
  });
  return { calls, errors };
}

test("login and registration use original API payloads", async ({ page }) => {
  const { calls, errors } = await setup(page, false);
  await page.goto("/trips");
  await expect(page).toHaveURL(/login/);
  await page.getByRole("button", { name: "创建账号", exact: true }).click();
  await page.getByLabel("用户名", { exact: true }).fill("旅行者");
  await page.getByLabel("邮箱地址").fill(user.email);
  await page.getByLabel("密码", { exact: true }).fill("secret123");
  await page.getByLabel("确认密码").fill("secret123");
  await page.getByRole("button", { name: "获取验证码" }).click();
  await expect(page.getByRole("button", { name: /\d+s/ })).toBeDisabled();
  await page.getByLabel("邮箱验证码").fill("1234");
  await page.getByRole("button", { name: "创建账号", exact: true }).click();
  await expect(page).toHaveURL(/map/);
  expect(calls.find((c) => c.path === "/user/register")?.body).toMatchObject({
    code: "1234",
    password: "secret123",
    confirm_password: "secret123",
    username: "旅行者",
  });
  expect(errors).toEqual([]);
});

test("map search and light city creates records", async ({ page }) => {
  const { calls, errors } = await setup(page);
  await page.goto("/map");
  await page.getByLabel("搜索城市").fill("成都");
  await page.getByRole("button", { name: "成都" }).click();
  await page.getByRole("button", { name: "点亮这座城市" }).click();
  await expect(page.getByRole("button", { name: "取消点亮" })).toBeVisible();
  expect(
    calls.some((c) => c.path === "/cities/light" && c.body.adcode === "510100"),
  ).toBe(true);
  await page.getByRole("button", { name: "重置地图视角" }).click();
  await page.waitForFunction(
    () => !document.querySelector(".leaflet-zoom-anim"),
  );
  await page.screenshot({
    path: `test-results/map-${test.info().project.name}.png`,
    fullPage: true,
  });
  expect(errors).toEqual([]);
});

test("protected deletes show backend business errors without losing records", async ({
  page,
}) => {
  const { errors } = await setup(page);
  await page.route("**/api/trips/1", async (route) => {
    if (route.request().method() === "DELETE")
      await route.fulfill({
        status: 400,
        json: { detail: "该旅行有消费记录, 请先删除账单后再删除旅行" },
      });
    else await route.fallback();
  });
  await page.goto("/trips/1");
  await page.getByRole("button", { name: "删除旅行", exact: true }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(
    page.getByRole("alert").filter({ hasText: "请先删除账单" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "关闭弹窗" }).click();
  await expect(page.getByRole("cell", { name: "¥80.00" })).toBeVisible();
  expect(errors).toEqual([]);
});

test("trip CRUD, bill edit and delete, notes, empty state", async ({
  page,
}) => {
  const { calls, errors } = await setup(page);
  await page.goto("/trips");
  await page.getByRole("link", { name: /杭州 · 第 1 次旅程/ }).click();
  await expect(page.getByText("西湖边的秋天很好看。")).toBeVisible();
  await page.getByRole("button", { name: "记一笔", exact: true }).click();
  await page.getByLabel("金额（元）").fill("125.50");
  await page.getByLabel("分类", { exact: true }).selectOption("4");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(
    page.getByRole("cell", { name: "¥125.50", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "修改账单 2", exact: true }).click();
  await page.getByLabel("金额（元）").fill("150");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(
    page.getByRole("cell", { name: "¥150.00", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "写笔记", exact: true }).click();
  await page.getByLabel("旅行笔记").fill("这是我的新笔记");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.getByText("这是我的新笔记")).toBeVisible();
  await page.getByRole("button", { name: "删除账单 2", exact: true }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(
    page.getByRole("cell", { name: "¥150.00", exact: true }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "清空账单", exact: true }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(
    page.getByRole("heading", { name: "还没有花费记录" }),
  ).toBeVisible();
  expect(calls.find((c) => c.path === "/bills/add")?.body).toMatchObject({
    amount: "125.50",
    category: 4,
    trip_id: 1,
  });
  expect(errors).toEqual([]);
});

test("city plans and category budgets can be updated", async ({ page }) => {
  const { calls, errors } = await setup(page);
  await page.goto("/plans");
  await page.getByRole("button", { name: "编辑杭州计划" }).click();
  await page
    .getByLabel("旅行计划", { exact: true })
    .fill("第一天西湖，第二天灵隐寺");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.getByText("第一天西湖，第二天灵隐寺")).toBeVisible();
  await page.getByRole("button", { name: "编辑预算 1" }).click();
  await page.getByLabel("预算金额（元）").fill("600");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.getByText("剩余预算 ¥520.00")).toBeVisible();
  await page.getByRole("button", { name: "设预算", exact: true }).click();
  await page.getByLabel("选择城市", { exact: true }).fill("杭州");
  await page.getByLabel("分类", { exact: true }).selectOption("6");
  await page.getByLabel("自定义分类", { exact: true }).fill("保险");
  await page.getByLabel("预算金额（元）").fill("100");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.getByRole("heading", { name: "保险" })).toBeVisible();
  expect(
    calls.some(
      (c) =>
        c.path === "/budget/set" &&
        c.body.category === 6 &&
        c.body.custom_category === "保险",
    ),
  ).toBe(true);
  expect(errors).toEqual([]);
});

test("planning draft prefills saved data, keeps history and sends only after editing", async ({ page }) => {
  const { calls, errors } = await setup(page);
  await page.addInitScript(() => localStorage.setItem("tracord.web.chat.42", JSON.stringify([
    { id: "old", role: "assistant", raw: "之前的对话" },
  ])));
  await page.goto("/plans?city=330100");
  await page.getByRole("button", { name: "让 AI 帮我规划" }).click();
  await expect(page).toHaveURL(/\/assistant$/);
  const input = page.getByRole("textbox", { name: "发送给旅行助手的消息" });
  const expected = "请帮我规划去杭州的旅行行程。\n目的地：杭州\n总预算：500.00 元\n分类预算参考：餐饮 500.00 元\n已有计划：\n去西湖看日落";
  await expect(input).toHaveValue(expected);
  await expect(page.getByText("之前的对话", { exact: true })).toBeVisible();
  expect(calls.filter((c) => c.path === "/agent/chat")).toHaveLength(0);
  expect(calls.find((c) => c.path.endsWith("/ai-draft"))?.auth).toBe("Bearer access");
  await page.screenshot({ path: `test-results/planning-draft-${test.info().project.name}.png`, fullPage: true });
  await input.fill(expected + "\n出发地：上海；天数：3；人数：2。");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByRole("heading", { name: "1 天的旅行提案" })).toBeVisible();
  expect(calls.filter((c) => c.path === "/agent/chat").map((c) => c.body)).toEqual([
    { query: expected + "\n出发地：上海；天数：3；人数：2。", mode: "travel_plan", request_id: expect.any(String), remember_plan: true },
  ]);
  expect(errors).toEqual([]);
});

test("planning draft selects a city, reports missing data and permits retry", async ({ page }) => {
  const { calls, errors } = await setup(page);
  await page.goto("/plans");
  await page.getByRole("button", { name: "让 AI 帮我规划" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("目的地城市", { exact: true }).fill("上海");
  await dialog.getByRole("button", { name: "生成规划草稿" }).click();
  await expect(dialog.getByRole("alert")).toHaveText("请先保存这座城市的计划或预算");
  await expect(page).toHaveURL(/\/plans$/);
  await dialog.getByLabel("目的地城市", { exact: true }).fill("杭州");
  await dialog.getByRole("button", { name: "生成规划草稿" }).click();
  await expect(page).toHaveURL(/\/assistant$/);
  await expect(page.getByRole("textbox", { name: "发送给旅行助手的消息" })).toHaveValue(/目的地：杭州/);
  expect(calls.filter((c) => c.path === "/agent/chat")).toHaveLength(0);
  await page.reload();
  await expect(page.getByRole("textbox", { name: "发送给旅行助手的消息" })).toHaveValue("");
  expect(errors).toEqual([]);
});

test("dated draft shows SSE status, railway provenance and budget revision", async ({ page }) => {
  const { errors } = await setup(page);
  const submissions: Record<string, unknown>[] = [];
  const draftRef = { thread_id: "8bf53f96-906d-4c96-aeec-5dea1765ea85", revision: 1 };
  const date = "2026-12-01";
  const dated = {
    ...plan,
    warning: "未安排必去景点：灵隐寺",
    unmet_attractions: ["灵隐寺"],
    itinerary: [{ day: 1, date, activities: [
      {
        type: "train", position: "上海虹桥", start: "上海", end: "杭州", vehicle: "G101",
        start_time: "08:00", cost: 50, transport_status: "date_matched", service_date: date,
        queried_at: "2026-11-25T15:00:00+08:00",
      },
      {
        type: "accommodation", position: "杭州参考住宿", start_time: "16:00", cost: 200,
        source_status: "reference", source_reason: "timeout",
      },
      {
        type: "train", position: "杭州东", start: "杭州", end: "上海", vehicle: "G102",
        start_time: "19:00", cost: 50, transport_status: "reference", service_date: "2026-11-26",
      },
    ] }],
  };
  await page.route("**/api/agent/chat", (route) => {
    expect(route.request().headers().accept).toBe("text/event-stream");
    submissions.push(route.request().postDataJSON());
    const event = (name: string, data = {}) =>
      `event: ${name}\ndata: ${JSON.stringify({ version: 1, ...data })}\n\n`;
    return route.fulfill({
      contentType: "text/event-stream",
      body: event("start") + event("stage", { stage: "search" }) + event("result", {
        result: { status: "partial", message: "", data: { ...dated, draft: draftRef } },
      }) + (submissions.length === 2 ? "" : event("done")),
    });
  });
  await page.goto("/plans?city=330100");
  await page.getByRole("button", { name: "让 AI 帮我规划" }).click();
  const input = page.getByLabel("发送给旅行助手的消息");
  await expect(input).toHaveValue(/目的地：杭州/);
  const draft = await input.inputValue() + `\n出发地：上海\n出发日期：${date}\n天数：1\n人数：2\n必去景点：灵隐寺`;
  await input.fill(draft);
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText("部分满足", { exact: true })).toBeVisible();
  await expect(page.getByText("未安排必去景点：灵隐寺")).toBeVisible();
  await expect(page.getByText(/2026-12-01 班次 · 查询时票价.*北京时间/)).toBeVisible();
  await expect(page.getByText("参考班次与估价（参考日期 2026-11-26）")).toBeVisible();
  await expect(page.getByText("住宿参考估价，房源待确认 · 查询超时")).toBeVisible();

  await page.reload();
  await page.getByRole("button", { name: "修改预算" }).click();
  await expect(input).toHaveValue("总预算：");
  await input.pressSequentially("650");
  await expect(input).toHaveValue("总预算：650");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText("执行中断，未收到完整响应。")).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "重试上次发送" }).click();
  await expect(page.getByRole("button", { name: "重试上次发送" })).toHaveCount(0);
  expect(submissions).toEqual([
    { query: draft, mode: "travel_plan", request_id: expect.any(String), remember_plan: true },
    { query: "总预算：650", request_id: expect.any(String), remember_plan: true, ...draftRef },
    submissions[1],
  ]);
  expect(errors).toEqual([]);
});

test("planning draft shows truncation notice without sending", async ({ page }) => {
  const { calls, errors } = await setup(page);
  await page.route("**/api/plans/330100/ai-draft", (route) => route.fulfill({ json: {
    query: "请帮我规划去杭州的旅行行程。\n已有计划：很长的计划…", truncated: true,
  } }));
  await page.goto("/plans?city=330100");
  await page.getByRole("button", { name: "让 AI 帮我规划" }).click();
  await expect(page).toHaveURL(/\/assistant$/);
  await expect(page.getByText("计划内容较长，草稿已截取开头。发送前可补充关键要求。")).toBeVisible();
  await expect(page.getByRole("textbox", { name: "发送给旅行助手的消息" })).toHaveValue(/很长的计划…/);
  expect(calls.filter((c) => c.path === "/agent/chat")).toHaveLength(0);
  expect(errors).toEqual([]);
});

test("AI itinerary renders, persists by user, clears without touching records", async ({
  page,
}) => {
  const { calls, errors } = await setup(page);
  await page.goto("/assistant");
  await page.getByRole("button", { name: /安排一段旅行/ }).click();
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "1 天的旅行提案" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "西湖", exact: true }),
  ).toBeVisible();
  await expect(page.getByText("地铁前往", { exact: false })).toBeVisible();
  await page.screenshot({
    path: `test-results/chat-${test.info().project.name}.png`,
    fullPage: true,
  });
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "1 天的旅行提案" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "清空对话", exact: true }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(
    page.getByRole("heading", { name: "下一站，想去哪里？" }),
  ).toBeVisible();
  expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(0);
  expect(errors).toEqual([]);
});

test("guide citations can be opened and survive a reload", async ({ page }) => {
  const { errors } = await setup(page);
  await page.route("**/api/agent/chat", (route) => route.fulfill({
    contentType: "text/event-stream; charset=utf-8",
    body: `event: result\ndata: ${JSON.stringify({
      version: 1, result: {
        status: "success", message: "故宫是明清皇家宫殿。", data: null,
        citations: [{ doc_id: "doc-beijing", chunk_id: "chunk-palace", source: "china_city_guide.txt",
          title: "北京", quote: "故宫博物院：明清皇家宫殿建筑群。" }],
      },
    })}\n\nevent: done\ndata: {"version":1}\n\n`,
  }));
  await page.goto("/assistant");
  await page.getByLabel("发送给旅行助手的消息").fill("故宫有什么特点？");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText("故宫是明清皇家宫殿。")).toBeVisible();
  const references = page.getByText("资料引用（1）", { exact: true });
  const quote = page.getByText("故宫博物院：明清皇家宫殿建筑群。", { exact: true });
  await expect(quote).toBeHidden();
  await references.click();
  await expect(quote).toBeVisible();
  await expect(page.getByText("北京 · china_city_guide.txt", { exact: true })).toBeVisible();
  await page.reload();
  await references.click();
  await expect(quote).toBeVisible();
  expect(errors).toEqual([]);
});

test("interrupted billing retries the same request after a reload", async ({ page }) => {
  const { errors } = await setup(page);
  const submissions: { query: string; request_id: string }[] = [];
  await page.route("**/api/agent/chat", async (route) => {
    submissions.push(route.request().postDataJSON());
    if (submissions.length === 1) return route.abort("failed");
    await route.fulfill({ contentType: "text/plain; charset=utf-8", body: "在杭州记账1笔，共80.00元。" });
  });
  await page.goto("/assistant");
  await page.getByLabel("发送给旅行助手的消息").fill("杭州午餐花了80元");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByRole("button", { name: "重试上次发送" })).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "重试上次发送" }).click();
  await expect(page.getByText("在杭州记账1笔，共80.00元。", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "重试上次发送" })).toHaveCount(0);
  expect(submissions).toHaveLength(2);
  expect(submissions[0].request_id).toMatch(/^[0-9a-f-]{36}$/);
  expect(submissions[1]).toEqual(submissions[0]);
  expect(errors).toEqual([]);
});

test("billing references survive reload and retry, and clear with the conversation", async ({ page }) => {
  const { errors } = await setup(page);
  const submissions: Record<string, unknown>[] = [];
  await page.route("**/api/agent/chat", (route) => {
    const body = route.request().postDataJSON();
    submissions.push(body);
    if (submissions.length === 2) return route.abort("failed");
    const result = {
      status: "success", message: "账单回复" + submissions.length,
      data: submissions.length === 1 ? { billing_ref: body.request_id } : null,
    };
    return route.fulfill({
      contentType: "text/event-stream",
      body: `event: result\ndata: ${JSON.stringify({ version: 1, result })}\n\nevent: done\ndata: {"version":1}\n\n`,
    });
  });
  await page.goto("/assistant");
  async function send(text: string) {
    await page.getByLabel("发送给旅行助手的消息").fill(text);
    await page.getByRole("button", { name: "发送", exact: true }).click();
  }
  await send("记账：青岛晚饭83元");
  await expect(page.getByText("账单回复1")).toBeVisible();
  await page.reload();
  await send("上一笔多少钱？");
  await expect(page.getByRole("button", { name: "重试上次发送" })).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "重试上次发送" }).click();
  await expect(page.getByText("账单回复3")).toBeVisible();
  expect(submissions[1].billing_ref).toEqual(submissions[0].request_id);
  expect(submissions[2]).toEqual(submissions[1]);
  await page.getByRole("button", { name: "清空对话" }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(page.getByText("账单回复3")).toHaveCount(0);
  await send("上一笔多少钱？");
  await expect(page.getByText("账单回复4")).toBeVisible();
  expect(submissions[3]).not.toHaveProperty("billing_ref");
  expect(errors).toEqual([]);
});

test("ordinary chat resumes the active itinerary after reload", async ({ page }) => {
  await setup(page);
  const draft = { thread_id: "8bf53f96-906d-4c96-aeec-5dea1765ea85", revision: 1 };
  const submissions: Record<string, unknown>[] = [];
  await page.route("**/api/agent/chat", (route) => {
    submissions.push(route.request().postDataJSON());
    const first = submissions.length === 1;
    const frame = {
      version: 1,
      result: {
        status: first ? "clarification" : "success",
        message: first ? "请补充人数。" : "已更新人数。",
        data: { draft: { ...draft, revision: submissions.length } },
      },
    };
    return route.fulfill({
      contentType: "text/event-stream",
      body: `event: result\ndata: ${JSON.stringify(frame)}\n\nevent: done\ndata: {"version":1}\n\n`,
    });
  });
  await page.goto("/assistant");
  const input = page.getByLabel("发送给旅行助手的消息");
  await input.fill("帮我规划去杭州的行程");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText("请补充人数。")).toBeVisible();
  await page.reload();
  await expect(page.getByRole("button", { name: "退出规划" })).toBeVisible();
  await input.fill("人数 2 人");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText("已更新人数。")).toBeVisible();
  expect(submissions).toEqual([
    { query: "帮我规划去杭州的行程", request_id: expect.any(String), remember_plan: true },
    { query: "人数 2 人", request_id: expect.any(String), remember_plan: true, ...draft },
  ]);
});

test("uncertain business outcomes prompt verification without offering resend", async ({ page }) => {
  await setup(page);
  const message = "业务工具已开始执行，请先查看账单或城市记录。";
  await page.route("**/api/agent/chat", (route) => route.fulfill({
    contentType: "text/event-stream",
    body: `event: result\ndata: ${JSON.stringify({ version: 1, result: {
      status: "tool_error", message, data: null, code: "operation_outcome_unknown",
    } })}\n\nevent: done\ndata: {"version":1}\n\n`,
  }));
  await page.goto("/assistant");
  await page.getByLabel("发送给旅行助手的消息").fill("记一笔杭州餐饮28元");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText(message)).toBeVisible();
  await expect(page.getByRole("button", { name: "重试上次发送" })).toHaveCount(0);
  await page.reload();
  await expect(page.getByText(message)).toBeVisible();
  await expect(page.getByRole("button", { name: "重试上次发送" })).toHaveCount(0);
});

test("malformed itinerary leaves the assistant usable", async ({ page }) => {
  const { errors } = await setup(page);
  const invalid = { ...plan, warning: { text: "预算不足" } };
  await page.route("**/api/agent/chat", (route) => route.fulfill({
    contentType: "text/plain; charset=utf-8",
    body: `这里是旅行建议。⟦PLAN⟧${JSON.stringify(invalid)}⟦/PLAN⟧`,
  }));
  await page.goto("/assistant");
  await page.getByLabel("发送给旅行助手的消息").fill("安排旅行");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText("这里是旅行建议。", { exact: true })).toBeVisible();
  await expect(page.getByText(/行程数据未完整返回或格式异常/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "1 天的旅行提案" })).toHaveCount(0);
  await expect(page.getByLabel("发送给旅行助手的消息")).toBeEditable();
  expect(errors).toEqual([]);
});

test("403 expired token is refreshed once and retried", async ({ page }) => {
  const { calls, errors } = await setup(page);
  await page.route("**/api/cities/lighted", async (route) => {
    if (route.request().headers().authorization !== "Bearer renewed") {
      await route.fulfill({ status: 403, json: { detail: "Token已过期" } });
    } else {
      expect(route.request().headers().authorization).toBe("Bearer renewed");
      await route.fulfill({ json: { adcode: ["330100"] } });
    }
  });
  await page.goto("/map");
  await expect(page.getByRole("button", { name: "取消点亮" })).toBeEnabled();
  expect(calls.filter((c) => c.path === "/user/refresh-token")).toHaveLength(1);
  expect(errors).toEqual([]);
});

test("unavailable backend shows error and supports retry", async ({ page }) => {
  const { errors } = await setup(page);
  await page.route("**/api/trips", (route) =>
    route.fulfill({ status: 500, json: { detail: "数据库暂不可用" } }),
  );
  await page.goto("/trips");
  await expect(
    page.getByRole("alert").filter({ hasText: "数据库暂不可用" }),
  ).toBeVisible();
  await page.unroute("**/api/trips");
  await page.getByRole("button", { name: "重新加载" }).click();
  await expect(
    page.getByRole("link", { name: /杭州 · 第 1 次旅程/ }),
  ).toBeVisible();
  expect(errors).toEqual([]);
});

test("create a trip and remove notes, plans, budgets and trip with confirmations", async ({
  page,
}) => {
  const { calls, errors } = await setup(page);
  await page.goto("/trips");
  await expect(
    page.getByRole("link", { name: /杭州 · 第 1 次旅程/ }),
  ).toBeVisible();
  await page.getByRole("button", { name: "新建旅行" }).click();
  await page.getByLabel("选择城市", { exact: true }).fill("杭州");
  await page.getByRole("button", { name: "创建旅行记录" }).click();
  await expect(
    page.getByRole("link", { name: /杭州 · 第 2 次旅程/ }),
  ).toBeVisible();
  await page.getByRole("link", { name: /杭州 · 第 1 次旅程/ }).click();
  await page.getByRole("button", { name: "删除笔记 1", exact: true }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(
    page.getByRole("heading", { name: "把这一刻写下来" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "清空账单" }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(
    page.getByRole("heading", { name: "还没有花费记录" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "删除旅行", exact: true }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(page).toHaveURL(/\/trips$/);
  await page.goto("/plans");
  await page.getByRole("button", { name: "删除杭州计划" }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(
    page.getByRole("heading", { name: "把向往，变成一份计划" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "删除预算 1" }).click();
  await page.getByRole("button", { name: "确认删除" }).click();
  await expect(
    page.getByRole("heading", { name: "给旅途留一点余量" }),
  ).toBeVisible();
  expect(
    calls.some((c) => c.path === "/trips/add" && c.body.adcode === "330100"),
  ).toBe(true);
  expect(errors).toEqual([]);
});
