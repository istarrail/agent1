import { useEffect, useRef, useState } from "react";
import { Compass, ArrowUpRight, Mail, ArrowLeft } from "lucide-react";
import { api, ApiError, setSession } from "../api";
import { ActionForm } from "../components";
import { useApp } from "../context";

export default function AuthPage() {
  const [register, setRegister] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [username, setUsername] = useState("");
  const [code, setCode] = useState("");
  const [cooldown, setCooldown] = useState(0);
  const [sending, setSending] = useState(false);
  const codeLock = useRef(false);
  const { notify } = useApp();
  useEffect(() => {
    if (cooldown > 0) {
      const timer = setTimeout(() => setCooldown((n) => n - 1), 1000);
      return () => clearTimeout(timer);
    }
  }, [cooldown]);
  async function sendCode() {
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email))
      return notify("请先填写有效邮箱", true);
    if (codeLock.current || cooldown) return;
    codeLock.current = true;
    setSending(true);
    try {
      await api.sendCode(email);
      setCooldown(60);
      notify("验证码已发送，请检查邮箱");
    } catch (e) {
      if (e instanceof ApiError && e.retryAfter) setCooldown(e.retryAfter);
      notify(e instanceof Error ? e.message : "发送失败", true);
    } finally {
      codeLock.current = false;
      setSending(false);
    }
  }
  return (
    <div className="auth-shell">
      <section className="auth-story">
        <a className="brand" href="/login">
          <Compass size={33} />
          <span>
            迹录<small>TRACORD / WEB</small>
          </span>
        </a>
        <div className="story-copy">
          <span className="eyebrow">COLLECT MOMENTS, NOT THINGS</span>
          <h1>
            去看看世界，
            <br />
            也记住自己<span>。</span>
          </h1>
          <p>
            一张足迹地图，一本旅行手账，
            <br />
            和一个随时陪你出发的 AI 助手。
          </p>
          <div className="story-tags">
            <span>城市足迹</span>
            <span>智慧行程</span>
            <span>旅行记账</span>
          </div>
        </div>
        <div className="landscape" aria-hidden="true">
          <div className="sun" />
          <div className="hill hill-back" />
          <div className="hill hill-front" />
          <div className="trail" />
          <span className="landscape-caption">
            YOUR NEXT CHAPTER STARTS HERE ↗
          </span>
        </div>
      </section>
      <section className="auth-form-wrap">
        <div className="auth-form">
          <span className="eyebrow">
            {register ? "START YOUR JOURNEY" : "WELCOME BACK"}
          </span>
          <h2>{register ? "开启你的旅行手账" : "好久不见，旅行者"}</h2>
          <p className="muted">
            {register
              ? "创建账号，收藏每一段值得记住的时光。"
              : "登录后，继续书写你的下一段旅程。"}
          </p>
          <ActionForm
            key={String(register)}
            submit={register ? "创建账号" : "登录并出发"}
            action={async () => {
              if (register && password !== confirm)
                throw new Error("两次输入的密码不一致");
              const result = register
                ? await api.register({
                    email,
                    username,
                    password,
                    confirm_password: confirm,
                    code,
                  })
                : await api.login(email, password);
              setSession(result);
            }}
          >
            {register && (
              <label className="field">
                用户名
                <input
                  autoComplete="username"
                  required
                  minLength={3}
                  maxLength={20}
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="给自己一个旅行者名字"
                />
              </label>
            )}
            <label className="field">
              邮箱地址
              <input
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
              />
            </label>
            <label className="field">
              密码
              <input
                type="password"
                required
                minLength={6}
                maxLength={20}
                autoComplete={register ? "new-password" : "current-password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="6–20 位密码"
              />
            </label>
            {register && (
              <>
                <label className="field">
                  确认密码
                  <input
                    type="password"
                    autoComplete="new-password"
                    required
                    minLength={6}
                    maxLength={20}
                    value={confirm}
                    onChange={(e) => setConfirm(e.target.value)}
                  />
                </label>
                <label className="field">
                  邮箱验证码
                  <div className="input-action">
                    <input
                      required
                      minLength={4}
                      maxLength={4}
                      value={code}
                      onChange={(e) => setCode(e.target.value)}
                      placeholder="4 位验证码"
                    />
                    <button
                      type="button"
                      className="btn secondary"
                      disabled={sending || cooldown > 0}
                      onClick={sendCode}
                    >
                      <Mail size={16} />
                      {cooldown
                        ? `${cooldown}s`
                        : sending
                          ? "发送中"
                          : "获取验证码"}
                    </button>
                  </div>
                </label>
              </>
            )}
          </ActionForm>
          <div className="auth-switch">
            {register ? "已经有账号？" : "第一次来到迹录？"}
            <button className="link" onClick={() => setRegister((v) => !v)}>
              {register ? (
                <>
                  <ArrowLeft size={15} />
                  返回登录
                </>
              ) : (
                <>
                  创建账号
                  <ArrowUpRight size={15} />
                </>
              )}
            </button>
          </div>
          <p className="auth-footnote">每一段旅程，都有属于你的坐标。</p>
        </div>
      </section>
    </div>
  );
}
