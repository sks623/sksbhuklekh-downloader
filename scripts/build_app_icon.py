"""Render the Bhulekh land-parcel/location icon as a multi-resolution Windows ICO."""
from pathlib import Path
from PIL import Image,ImageDraw

ROOT=Path(__file__).resolve().parents[1]


def main():
    image=Image.new('RGBA',(1024,1024),(0,0,0,0));draw=ImageDraw.Draw(image)
    draw.rounded_rectangle((32,32,992,992),radius=220,fill='#2e2925')
    # A compact cadastral map, retaining the dashboard's cream/terracotta colors.
    draw.rounded_rectangle((180,480,844,835),radius=38,fill='#f6f2e9')
    for points in (((190,620),(830,620)),((375,490),(375,825)),((625,490),(625,825)),((190,730),(830,730))):
        draw.line(points,fill='#d7c5ad',width=18)
    draw.ellipse((365,167,659,461),fill='#d26949')
    draw.polygon(((380,356),(644,356),(512,595)),fill='#d26949')
    draw.ellipse((456,258,568,370),fill='#f6f2e9')
    folder=ROOT/'assets/packaging';folder.mkdir(parents=True,exist_ok=True)
    image.save(folder/'bhulekh.png')
    image.resize((256,256),Image.Resampling.LANCZOS).save(folder/'bhulekh.ico',sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])


if __name__=='__main__':main()
