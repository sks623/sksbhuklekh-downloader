"""Source launcher and portable benchmark command."""
import sys

def main():
    if len(sys.argv)>1 and sys.argv[1]=='benchmark-portable':
        from src.portable_benchmark import main as benchmark
        benchmark(sys.argv[2:])
    else:
        from launcher import main as launch
        launch()

if __name__=='__main__': main()
