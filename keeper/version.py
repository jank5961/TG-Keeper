"""Build metadata. Only the publisher may configure the update source and public key."""
VERSION='0.4.0'
UPGRADE_CODE='57262974-75cf-4f08-a9db-225f5bb56272'
REPOSITORY=''  # owner/repository
PUBLIC_KEY=''  # 32-byte Ed25519 public key, hex encoded
NOTES=(
    '便携模式独立保存账号和备份，常规版继续使用原账号库。',
    '支持批量改分组、拖动排序和查看诊断日志，优化多账号搜索和筛选。',
    '官方通知按时间排列，查看后更新未读数。可选托盘提醒，默认关闭。',
    '改进退出时的资源清理，支持本机备份恢复和跨电脑迁移资料。',
)
