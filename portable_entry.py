"""The portable application always starts with its own local-data directory."""
from desktop import main


if __name__=='__main__':
    main(portable_build=True)
