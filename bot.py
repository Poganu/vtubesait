import aiohttp
from datetime import datetime, timezone
from twitchio.ext import commands

TWITCH_TOKEN = 'oauth:токен'
CLIENT_ID = 'айди'
CHANNELS = ['koki_nox','amuukko']
SITE_API_URL = 'http://localhost:5000/api/twitch/report'
BOT_API_SECRET = '100900'


class ReportBot(commands.Bot):
    def __init__(self):
        super().__init__(token=TWITCH_TOKEN, prefix='!', initial_channels=CHANNELS)

    async def event_ready(self):
        print(f'Бот {self.nick} запущен и слушает каналы: {", ".join(CHANNELS)}')

    async def get_stream_uptime(self, channel_name: str) -> str:
        domain = 'api.' + 'twitch.tv'
        api_endpoint = f'https://{domain}/helix/streams'
        params = {'user_login': channel_name}
        headers = {
            'Client-ID': CLIENT_ID,
            'Authorization': 'Bearer ' + TWITCH_TOKEN.replace('oauth:', '')
        }
        async with aiohttp.ClientSession() as session:
            async with session.get(api_endpoint, params=params, headers=headers) as resp:
                if resp.status != 200:
                    return f'Ошибка API Twitch ({resp.status})'
                data = await resp.json()
                streams = data.get('data', [])
                if not streams:
                    return 'Стрим оффлайн'

                started_at_str = streams[0]['started_at']
                started_at = datetime.fromisoformat(started_at_str.replace('Z', '+00:00'))
                delta = datetime.now(timezone.utc) - started_at

                total_seconds = int(delta.total_seconds())
                hours, remainder = divmod(total_seconds, 3600)
                minutes, seconds = divmod(remainder, 60)
                return f'{hours:02d}:{minutes:02d}:{seconds:02d}'

    @commands.command(name='репорт', aliases=['report'])
    async def report_command(self, ctx: commands.Context, *, reason: str = 'Без комментария'):
        channel_name = ctx.channel.name
        reporter = ctx.author.name
        uptime = await self.get_stream_uptime(channel_name)

        payload = {
            'secret': BOT_API_SECRET,
            'channel': channel_name,
            'reporter': reporter,
            'reason': reason,
            'stream_uptime': uptime
        }

        async with aiohttp.ClientSession() as session:
            async with session.post(SITE_API_URL, json=payload) as resp:
                if resp.status == 201:
                    await ctx.send(f'@{reporter}, репорт передан редакции! (Стрим: {channel_name}, таймкод: {uptime})')
                else:
                    print(f'Ошибка отправки на сайт: {resp.status}')


if __name__ == '__main__':
    bot = ReportBot()
    bot.run()