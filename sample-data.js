// GitHub Trending, all repositories, all languages. Order is the source's published order.
// `week` is GitHub's “stars this week” figure. It is not a comparison of two total-star snapshots.
window.LibrarySnapshot = {
  source: 'https://github.com/trending?since=weekly',
  label: 'GitHub 周榜快照',
  captured: '2026-12-02T11:37:57+08:00',
  items: [
    {
      slug: 'backnotprop/plannotator',
      description: '在同一处批注开发计划、审阅代码，把团队反馈交回给编程助手。',
      category: '开发协作', language: 'TypeScript', stars: 16084, week: 1222
    },
    {
      slug: 'google-labs-code/stitch-skills',
      description: '让编程助手通过 MCP 使用 Stitch 的界面设计技能。',
      category: '界面设计', language: 'TypeScript', stars: 15323, week: 2622
    },
    {
      slug: 'GoogleChrome/modern-web-guidance-src',
      description: '为编程助手提供现代 Web 开发实践指南。',
      category: 'Web 开发', language: 'TypeScript', stars: 12267, week: 1487
    },
    {
      slug: 'n8n-io/nod',
      description: '在自己的电脑上运行个人助手，处理网页任务并在行动前请求确认。',
      category: '个人助手', language: 'TypeScript', stars: 6029, week: 2504
    },
    {
      slug: 'alibaba/open-code-review',
      description: '结合规则检查和大模型审查，在具体代码行上给出修改意见。',
      category: '代码审查', language: 'Go', stars: 57740, week: 1761
    },
    {
      slug: 'mvanhorn/last30days-skill',
      description: '从多个社区和公开网页调研同一主题，整理有来源的总结。',
      category: '资料研究', language: 'Python', stars: 79031, week: 4939
    },
    {
      slug: 'ChromeDevTools/chrome-devtools-mcp',
      description: '通过 MCP 把 Chrome 开发者工具带给编程助手。',
      category: '浏览器工具', language: 'TypeScript', stars: 60109, week: 969
    },
    {
      slug: 'tradermonty/claude-trading-skills',
      description: '为 Claude Code 提供行情分析、图表与经济日历等投资研究技能。',
      category: '投资研究', language: 'Python', stars: 9395, week: 1116
    },
    {
      slug: 'ag-ui-protocol/ag-ui',
      description: '定义智能体与用户界面的交互协议，帮助开发者把智能体接入前端。',
      category: '交互协议', language: 'TypeScript', stars: 22414, week: 883
    },
    {
      slug: 'meta/astryx',
      description: '供设计师、开发者与 AI 助手使用的可定制开源设计系统。',
      category: '设计系统', language: 'TypeScript', stars: 34326, week: 1529
    },
    {
      slug: 'pookjw/HermesEnabler',
      description: '在 Apple Watch 上启用 Hermès 表盘。',
      category: '手表工具', language: 'Objective-C', stars: 2729, week: 253
    },
    {
      slug: 'we-promise/sure',
      description: '由社区开发和维护的个人财务管理应用。',
      category: '个人财务', language: 'Ruby', stars: 18736, week: 1015
    },
    {
      slug: 'obsidianmd/obsidian-skills',
      description: '让智能体处理 Obsidian 笔记、Bases 数据库与 JSON Canvas 画布。',
      category: '知识管理', language: 'Shell', stars: 55653, week: 1935
    },
    {
      slug: 'dream-num/univer',
      description: '把文档编辑、表格计算、协作和文件处理集成到自己的产品。',
      category: '办公组件', language: 'TypeScript', stars: 32345, week: 826
    },
    {
      slug: 'kajisho5/ffmpeg-skill',
      description: '让编程助手在本机通过 FFmpeg 完成剪辑、字幕、构图调整与导出。',
      category: '视频工具', language: 'Python', stars: 13425, week: 2804
    }
  ].map((project) => ({
    ...project,
    avatar: 'assets/owners/' + project.slug.split('/')[0].toLowerCase() + '.webp'
  }))
};
