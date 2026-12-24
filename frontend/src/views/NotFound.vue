<template>
  <div class="not-found">
    <h1 class="page-title">404</h1>
    <p class="text-secondary">页面不存在或已被移除。</p>
    <router-link to="/screener">
      <el-button type="primary">返回选股首页</el-button>
    </router-link>
  </div>
</template>

<style scoped>
.not-found {
  max-width: 480px;
  margin: 120px auto 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 16px;
}
</style>
