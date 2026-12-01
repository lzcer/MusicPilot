<script setup lang="ts">
import { ref } from 'vue'
import { ApiError } from '../api'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()
const username = ref('')
const password = ref('')
const loading = ref(false)
const error = ref('')

async function login() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    await auth.login(username.value, password.value)
    password.value = ''
  } catch (cause) {
    error.value =
      cause instanceof ApiError && cause.status === 401
        ? '用户名或密码错误'
        : '登录失败，请检查服务连接后重试。'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <main class="login-screen">
    <v-card class="login-card">
      <div class="login-brand">
        <img src="/favicon.png" width="48" height="48" alt="" />
        <div><strong>MusicPilot</strong><span>音乐库自动化</span></div>
      </div>
      <v-card-title class="login-heading">登录</v-card-title>
      <v-card-text>
        <v-form @submit.prevent="login">
          <v-text-field
            v-model="username"
            label="用户名"
            autocomplete="username"
          />
          <v-text-field
            v-model="password"
            label="密码"
            type="password"
            autocomplete="current-password"
          />
          <v-alert v-if="error" type="error" variant="tonal" class="mb-4">{{
            error
          }}</v-alert>
          <v-btn
            block
            variant="flat"
            color="primary"
            size="large"
            type="submit"
            :loading="loading"
            >登录</v-btn
          >
        </v-form>
      </v-card-text>
    </v-card>
  </main>
</template>

<style scoped>
.login-screen {
  min-height: 100dvh;
  padding: 32px 16px;
  background: #f6f8fb;
}
.login-card {
  width: min(440px, 100%);
  padding: 32px;
  border-color: var(--mp-border);
  box-shadow: 0 12px 48px rgb(32 44 64 / 6%);
}
.login-brand {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 32px;
}
.login-brand img {
  border-radius: 13px;
}
.login-brand strong {
  display: block;
  font-size: 23px;
  font-weight: 700;
  letter-spacing: -0.6px;
}
.login-brand span {
  display: block;
  margin-top: 4px;
  font-size: 12px;
  color: var(--mp-text-muted);
}
.login-heading {
  padding: 0 0 24px;
  font-size: 20px;
  font-weight: 650;
}
.login-card > .v-card-text {
  padding: 0;
}
.login-card .v-btn {
  margin-top: 8px;
}
@media (max-width: 600px) {
  .login-card {
    padding: 24px;
  }
}
</style>
