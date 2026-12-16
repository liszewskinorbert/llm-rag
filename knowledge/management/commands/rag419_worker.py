from django.core.management.base import BaseCommand
from knowledge.labjobs import work


class Command(BaseCommand):
    help = 'Wykonuje lokalną serię zleconą przez panel jakości.'

    def add_arguments(self, parser):
        parser.add_argument('run_id',type=int)

    def handle(self,*args,**opt):
        work(opt['run_id'])
