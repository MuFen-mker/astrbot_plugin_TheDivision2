"""模板渲染服务（Phase 2 抽取）。

只封装“取模板 → render → html_render”的通用异常处理；
各命令的模板名、options、缺失模板文案与周商旧图回退策略仍由调用方决定。
"""
from astrbot.api import logger


class RenderService:
    def __init__(self, plugin):
        self.plugin = plugin

    async def render(self, template_name, context, options, *, missing_message, log_label,
                     catch_template_errors=True):
        template = self.plugin.templates.get(template_name)
        if not template:
            logger.error(missing_message)
            return None, missing_message
        try:
            if isinstance(context, dict):
                html = template.render(**context)
            else:
                html = template.render(context)
        except Exception as e:
            if not catch_template_errors:
                raise
            logger.error(f"{log_label}模板渲染失败: {e}")
            return None, "生成图片失败，请稍后重试"
        try:
            img_url = await self.plugin.html_render(html, {}, options=options)
        except Exception as e:
            logger.error(f"{log_label}渲染失败: {e}")
            return None, "生成图片失败，请稍后重试"
        return img_url, None
